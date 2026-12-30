"""Runner for the nightly unattended curate pass. A headless `claude` agent follows the
curate skill on DEV ONLY, editing data files only (no code, no commit, no prod). This
runner owns the gate, the same shape as dupes_job.py and reusing dupes_gate's helpers:

  snapshot -> agent -> file-scope check -> verify dev (full suite + no new dupe
  clusters + event-count bound + no source the agent re-configured went from ok to
  broken) -> promote prod -> re-check prod -> commit. Any failed gate rolls the whole
  run back (git reset --hard + clean + redeploy both envs).

Also runs DISCOVERY every night (maintainer, 2026-11-30: "do the discover and curate every
day"; it started weekly, on Sundays, the same day): before the agent
starts, the runner calls src/discover.py (its own web-only claude call, writing new
finds into data/dev/sources.json as manual + unverified, no autocommit), then tells the
agent which communities just arrived so it verifies those first. This replaced the
separate astoria-calendar-dev-discover timer on 2026-11-30 (maintainer: curate should find
AND verify). `CURATE_DISCOVER=never` turns it off (e.g. to cut usage); a discovery failure
is logged and the curate pass carries on. A rolled-back run drops that night's finds too.

Also rules on the dupe review queue: entries the 05:00 dupe job parked as UNCERTAIN are
decided here, on Opus, the next night (see AGENT_PROMPT).

`--dry-run` builds the brief and prints the agent command; changes nothing.
"""
import datetime
import json
import os
import re
import subprocess
import sys

import dupes_gate
from scrapers.util import CLAUDE_FALLBACK, heal_stale_index_lock, resolve_claude

AGENT_TIMEOUT = 60 * 100
DISCOVER_TIMEOUT = 60 * 40
DISCOVER_WEEKDAY = None         # None = every night; 0-6 (Mon=0) = that weekday only
MAX_EVENT_DROP = 15
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = {env: os.path.join(REPO, "dist", env, "data") for env in ("dev", "prod")}
LOG = os.path.join(DIST["dev"], "curate_job.log")

# The ONLY files the unattended agent may change. Data, never code: a fetcher bug
# found at 2am is reported in the summary for a human, not patched blind.
AGENT_WRITABLE = (
    "data/dev/sources.json",
    "data/dev/venues.json",
    "data/dev/venue_research.json",
    "data/dev/candidates.json",
    "data/dev/dupe_review_queue.json",
)
COMMIT_PATHS = (*AGENT_WRITABLE, "data/prod/sources.json", "data/prod/venues.json")

AGENT_PROMPT = """\
Run the nightly unattended curate pass for this calendar. Read .claude/skills/curate/SKILL.md \
and follow Phases 1-4 and 6 (the Skill tool is unavailable in safe mode). Start by running \
`.venv/bin/python src/scripts/curate_brief.py dev` for the counts, problem sources, unpinned \
events and open dupe-queue entries; re-run it after deploys instead of `python -c`. \
To repair a `rendered`/headless fetch block, render the live page and test selectors with \
`.venv/bin/python src/scripts/render_probe.py URL --wait SEL --item SEL --select SEL`.

Overrides for this unattended run:
- DEV ONLY. Edit only data/dev/{sources,venues,venue_research,candidates}.json and \
data/dev/dupe_review_queue.json. Never edit code. Never git commit, promote, or run any \
ENV=prod command: a deterministic runner verifies your work and promotes it.
- Fix config, not code. If a fix needs a code change (a fetcher bug, a library upgrade), \
leave the source alone and say so in your summary under NEEDS A HUMAN.
- Scope: Astoria, Long Island City and Sunnyside only (ZIPs 11101-11106, 11109). \
Borough-wide or virtual-first orgs stay out.
- Never spoof a user agent or work around a bot wall, 403, 429 or connection reset. \
Blocked sources are left as they are.
- A source URL that now serves spam, gambling, a parked domain or an unrelated business: \
set its fetch to {"type": "manual"}, point `url` at a page you fetched and verified as the \
real org (or remove the url), and list it under NEEDS A HUMAN.
- A dead domain: repoint only to a page you fetched and verified. Otherwise leave it.
- Do not run discovery yourself (it is not on your allow-list). The runner runs it \
every night before you start and lists tonight's new finds at the end of this prompt; \
verify those first. Many "Astoria" results online are Astoria, OREGON (97103, 503 \
phone): delete such a find outright instead of keeping it. When you delete a find \
because its whole SITE is wrong for us (a citywide aggregator, an out-of-scope listing \
site), also add {"host": "<host>", "reason": "<one line>", "denied_on": "<today>"} to \
the top-level "discovery_denylist" in sources.json (add "allow_paths" for paths on that \
host that are fine) so discovery stops re-proposing it. For any community marked \
"unverified": true, verify it (in scope, real, active) and either wire a proper fetcher and drop the flag, or set \
"status": "closed" with "closed_on" if it is gone. Leave it if you cannot tell.
- Skip the calendar-dupe-check LLM scan (the 05:00 dupe job runs it). DO rule on every \
open dupe-queue entry the brief lists: fetch both events' pages. If they are more likely \
than not the same happening, add a dupe_supersedes rule keeping the official source (the \
venue or organizer's own page over an aggregator or curator; a supersede resurfaces the \
hidden copy on its own if the keeper disappears, so this is safe). If they are different \
happenings, leave both. Either way add "ruled_on": "<today>" and "ruling": "<one line>" to \
the entry. If both pages are unreachable, leave the entry unruled.
- sources.json is published in a public repository. Never copy a private person's email \
address or phone number into a note, even when the page prints it; say where it is \
listed instead. An organisation's own public contact line is fine.
- The maintainer trusts your judgment. Make every call yourself. Do not ask questions.

Finish by printing exactly this block as your last output:
CURATE SUMMARY: <one line, under 150 chars>
FIXED: <bullets or none>
ADDED: <bullets or none>
DUPES RULED: <bullets or none>
NEEDS A HUMAN: <bullets or none>
NOTES: <bullets or none>

NEEDS A HUMAN is only for something the maintainer must decide or do (a code fix, a card to \
confirm or delete, a call you could not make). Anything else, such as "checked, nothing \
to do", known limits, and counts, goes under NOTES. Do not repeat an item a later commit \
already fixed: check `git log --oneline -20` before listing a code problem.
"""

AGENT_ALLOWED_TOOLS = " ".join((
    "Read", "Glob", "Grep", "WebFetch",
    *(f"Edit({p})" for p in AGENT_WRITABLE),
    "Bash(make deploy ENV=dev:*)",
    "Bash(make refresh-report:*)",
    "Bash(make verify-rules:*)",
    "Bash(make check-dupes ENV=dev:*)",
    "Bash(make check-links ENV=dev:*)",
    "Bash(make geocode ENV=dev:*)",
    "Bash(.venv/bin/python src/scripts/curate_brief.py:*)",
    "Bash(.venv/bin/python src/scripts/probe_venues.py:*)",
    "Bash(.venv/bin/python src/scripts/render_probe.py:*)",
    "Bash(git status:*)",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    *(f"Bash(git checkout -- {p})" for p in AGENT_WRITABLE),
))


def build_agent_cmd(prompt=AGENT_PROMPT):
    # Opus, not Sonnet (unlike dupes_job): this pass is judgment and research —
    # broken vs genuinely empty, scope calls, hijacked domains, dupe rulings the
    # Sonnet dupe job declined to make. Same least-privilege harness otherwise:
    # dontAsk + a scoped allow-list, no MCP, --safe-mode keeps the Pi's CLAUDE.md
    # and memory out of a context that reads scraped (untrusted) pages.
    # Not --bare (forces API-key auth; this Pi is OAuth) and not --setting-sources ""
    # (strips the project skills); see the CLAUDE.md note on the two claude calls.
    return [(resolve_claude() or CLAUDE_FALLBACK), "-p", prompt,
            "--model", "claude-opus-5",
            "--permission-mode", "dontAsk",
            "--strict-mcp-config",
            "--safe-mode",
            "--allowedTools", AGENT_ALLOWED_TOOLS]


# ---- pure gate helpers (unit-tested in tests/test_curate_job.py) ----

def fetch_blocks(sources):
    """name -> fetch block for every community in a sources.json dict."""
    return {c.get("name"): c.get("fetch")
            for cat in sources.get("categories", []) for c in cat.get("communities", [])}


def reconfigured(before_sources, after_sources):
    """Names of existing sources whose fetch block the run changed (new ones excluded)."""
    b, a = fetch_blocks(before_sources), fetch_blocks(after_sources)
    return sorted(n for n in a if n in b and a[n] != b[n])


def report_status(report):
    out = {}
    for s in report.get("sources", []):
        # a name can appear twice (two QPL branches); ok wins if any copy is ok
        st = s.get("status")
        if out.get(s.get("name")) != "ok":
            out[s.get("name")] = st
    return out


def broken_by_run(names, before_status, after_status):
    """Re-configured sources that were ok before the run and are not ok after it."""
    return sorted(n for n in names
                  if before_status.get(n) == "ok" and after_status.get(n) != "ok")


def summary_line(agent_output):
    for line in reversed((agent_output or "").splitlines()):
        if line.startswith("CURATE SUMMARY:"):
            return line[len("CURATE SUMMARY:"):].strip()
    return ""


def summary_block(agent_output):
    text = agent_output or ""
    i = text.rfind("CURATE SUMMARY:")
    return text[i:].strip() if i >= 0 else ""


def discovery_due(today, override=None):
    """Nightly by default (DISCOVER_WEEKDAY None); CURATE_DISCOVER=always|never overrides."""
    o = (override or "").strip().lower()
    if o in ("always", "1", "yes"):
        return True
    if o in ("never", "0", "no"):
        return False
    return DISCOVER_WEEKDAY is None or today.weekday() == DISCOVER_WEEKDAY


def discovered(discover_output):
    """'Name -> category' for every find discover.py logged as added."""
    return re.findall(r"discover:\s+\+ (.+?)\s*$", discover_output or "", re.M)


def discovery_line(rc, output):
    if rc != 0:
        tail = next((ln for ln in reversed((output or "").splitlines()) if ln.strip()), "")
        return f"DISCOVER: failed (rc={rc}) — {tail.strip()[:160]}"
    added = discovered(output)
    return (f"DISCOVER: {len(added)} new unverified" + (": " + "; ".join(added) if added else ""))


def discovery_brief(added):
    if not added:
        return ""
    return ("\nTONIGHT'S DISCOVERY FINDS (just added to data/dev/sources.json as manual + "
            "unverified; verify these first, wire a fetcher where there is a calendar, "
            "delete any that are out of scope or not real):\n"
            + "\n".join(f"- {a}" for a in added) + "\n")


def summarize(action, n=0, detail=""):
    if action == "ok":
        return f"curate: {n} file(s) promoted to prod — {detail}"[:200]
    if action == "noop":
        return f"curate: nothing to change — {detail}"[:200] if detail else "curate: nothing to change"
    if action == "scope":
        return "curate: ROLLED BACK — agent changed files outside its allow-list: " + (detail or "?")
    if action == "rollback":
        return "curate: ROLLED BACK — " + (detail or "a gate failed") + "; dev+prod restored"
    if action == "abort":
        return "curate: aborted — working tree dirty at start; nothing run"
    if action == "timeout":
        return "curate: ROLLED BACK — agent timed out"
    return f"curate: {action}"


KUMA_STATUS_BY_ACTION = {"ok": "up", "noop": "up", "rollback": "down", "abort": "down",
                         "scope": "down", "timeout": "down"}


# ---- I/O ----

def _clean_env():
    e = dict(os.environ)
    e.pop("ASTORIA_BASE", None)
    e.pop("ASTORIA_DATA", None)
    return e


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO, env=_clean_env())
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _run_discover():
    """Run src/discover.py against data/dev, no autocommit. Returns (rc, output)."""
    env = dict(_clean_env(), ASTORIA_BASE=os.path.join(REPO, "data", "dev"),
               ASTORIA_DATA=DIST["dev"], ASTORIA_NO_AUTOCOMMIT="1")
    if env.get("OTEL_RESOURCE_ATTRIBUTES"):       # ops dashboard: count discovery as its own step
        env["OTEL_RESOURCE_ATTRIBUTES"] += ",step=discover"
    try:
        proc = subprocess.run([os.path.join(REPO, ".venv", "bin", "python"), "src/discover.py"],
                              capture_output=True, text=True, cwd=REPO, env=env,
                              timeout=DISCOVER_TIMEOUT)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "discover timed out"


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _git_json(rev, path):
    rc, out = _run(["git", "show", f"{rev}:{path}"])
    try:
        return json.loads(out) if rc == 0 else {}
    except ValueError:
        return {}


def tests_green(run):
    return run(["make", "test"])[0] == 0


def _notify(msg, status):
    # Own kuma monitor (CURATE_KUMA_PUSH_URL), so a curate rollback and a dupe
    # rollback don't overwrite each other's heartbeat.
    url = os.environ.get("CURATE_KUMA_PUSH_URL")
    if not url:
        return
    try:
        from notify import push
        os.environ["KUMA_PUSH_URL"] = url
        push(msg, status)
    except Exception:  # noqa: BLE001 — a status push must never fail the job
        pass


def _finish(action, n=0, detail="", block=""):
    msg = summarize(action, n, detail)
    print(msg)
    if block:
        print(block)
    _notify(msg, KUMA_STATUS_BY_ACTION.get(action, "up"))
    return 0


def _commit_msg(line, block):
    return ("data: nightly curate pass — " + (line or "verified changes")[:60] + "\n\n"
            + (block or "") + "\n\nApplied by the nightly curate agent (dev), verified by "
            "src/curate_job.py (make test green, no new check-dupes clusters, event drop "
            f"<= {MAX_EVENT_DROP}, no re-configured source broken) on dev and prod.")


def main(argv):
    if "--dry-run" in argv:
        print(_run([".venv/bin/python", "src/scripts/curate_brief.py", "dev"])[1])
        print(build_agent_cmd()[:2])
        return 0

    heal_stale_index_lock(REPO, print)
    if dupes_gate.dirty_tree(_run):
        return _finish("abort")

    dupes_gate.deploy(_run, "dev")
    dupes_gate.deploy(_run, "prod")
    head = dupes_gate.git_head(_run)            # after the baseline deploys' geocache commits
    before_dev = dupes_gate.event_count(os.path.join(DIST["dev"], "communities.json"))
    before_prod = dupes_gate.event_count(os.path.join(DIST["prod"], "communities.json"))
    before_status = report_status(_load(os.path.join(DIST["dev"], "refresh_report.json")))
    before_dev_dupes = dupes_gate.audit_clusters(
        _run, "dev", os.path.join(DIST["dev"], "dupe_check_report.json"))
    before_prod_dupes = dupes_gate.audit_clusters(
        _run, "prod", os.path.join(DIST["prod"], "dupe_check_report.json"))

    disc, added = "", []
    if discovery_due(datetime.date.today(), os.environ.get("CURATE_DISCOVER")):
        rc, dout = _run_discover()
        disc, added = discovery_line(rc, dout), (discovered(dout) if rc == 0 else [])
        print(disc)

    timed_out = False
    try:
        proc = subprocess.run(build_agent_cmd(AGENT_PROMPT + discovery_brief(added)), capture_output=True, text=True,
                              timeout=AGENT_TIMEOUT, cwd=REPO, env=_clean_env())
        out, err = proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "TIMEOUT"
    with open(LOG, "w", encoding="utf-8") as fh:
        fh.write(out + "\n---STDERR---\n" + err)
    line, block = summary_line(out), summary_block(out)
    if disc:
        block = (block + "\n" + disc).strip()

    if dupes_gate.new_commits_since(_run, head):
        dupes_gate.soft_reset(_run, head)
    if timed_out:
        dupes_gate.rollback(_run, head)
        return _finish("timeout")
    if not dupes_gate.dirty_tree(_run):
        return _finish("noop", detail=line, block=block)

    stray = dupes_gate.out_of_scope(dupes_gate.changed_paths(_run),
                                    allowed=(*AGENT_WRITABLE, *dupes_gate.RUNNER_WRITABLE))
    if stray:
        dupes_gate.rollback(_run, head)
        return _finish("scope", detail=", ".join(stray))

    # verify DEV from a clean deploy of the agent's final state
    dupes_gate.deploy(_run, "dev")
    changed = reconfigured(_git_json(head, "data/dev/sources.json"),
                           _load(os.path.join(REPO, "data", "dev", "sources.json")))
    after_status = report_status(_load(os.path.join(DIST["dev"], "refresh_report.json")))
    broke = broken_by_run(changed, before_status, after_status)
    if broke:
        dupes_gate.rollback(_run, head)
        return _finish("rollback", detail="broke " + ", ".join(broke), block=block)
    if not dupes_gate.gate(
            tests_green(_run),
            dupes_gate.no_new_dupes(before_dev_dupes, dupes_gate.audit_clusters(
                _run, "dev", os.path.join(DIST["dev"], "dupe_check_report.json"))),
            before_dev - dupes_gate.event_count(os.path.join(DIST["dev"], "communities.json")),
            MAX_EVENT_DROP):
        dupes_gate.rollback(_run, head)
        return _finish("rollback", detail="dev gate failed (suite, new dupes or event drop)",
                       block=block)

    dupes_gate.promote_sources(_run)
    dupes_gate.deploy(_run, "prod")
    if not dupes_gate.gate(
            True,
            dupes_gate.no_new_dupes(before_prod_dupes, dupes_gate.audit_clusters(
                _run, "prod", os.path.join(DIST["prod"], "dupe_check_report.json"))),
            before_prod - dupes_gate.event_count(os.path.join(DIST["prod"], "communities.json")),
            MAX_EVENT_DROP):
        dupes_gate.rollback(_run, head)
        return _finish("rollback", detail="prod gate failed", block=block)

    heal_stale_index_lock(REPO, print)
    n = dupes_gate.commit_paths(_run, _commit_msg(line, block), allowed=COMMIT_PATHS)
    return _finish("ok", n, detail=line, block=block)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
