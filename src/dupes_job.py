"""Runner for the daily self-healing dupe job. A headless `claude` agent runs the
calendar-dupe-check skill on DEV ONLY (no commit, no prod). This runner owns the gate:
snapshot -> run agent -> file-scope check -> verify dev (suite + no new audit clusters
+ event-count bound) -> promote prod and commit, or roll the whole run back (git reset
--hard + clean + redeploy). All make calls run in a CLEANED env: `make dupes-job` is invoked via $(TOOL), which EXPORTS
ASTORIA_BASE/ASTORIA_DATA (dev) and would otherwise override a nested `make ENV=prod`.
`--dry-run` runs the finders only and changes nothing."""
import os
import subprocess
import sys

import dupes_gate
from scrapers.paths import DUPES_JOB_LOG
from scrapers.util import CLAUDE_FALLBACK, heal_stale_index_lock, resolve_claude

AGENT_TIMEOUT = 60 * 40
MAX_EVENT_DROP = 8
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEV_COMMUNITIES = os.path.join(REPO, "dist", "dev", "data", "communities.json")
PROD_COMMUNITIES = os.path.join(REPO, "dist", "prod", "data", "communities.json")
DEV_DUPE_REPORT = os.path.join(REPO, "dist", "dev", "data", "dupe_check_report.json")
PROD_DUPE_REPORT = os.path.join(REPO, "dist", "prod", "data", "dupe_check_report.json")
COMMIT_MSG = ("fix(dupes): self-healing job — supersede/keying fixes\n\n"
              "Applied by the daily calendar-dupe-check agent, verified by the runner "
              "(test-dedupe + test-dupescan green, no new check-dupes clusters on "
              "dev or prod, event drop within bound). "
              "Details in each rule's reason field + dist/dev/data/dupes_job.log.")

AGENT_PROMPT = (
    "Use the calendar-dupe-check skill (Read .claude/skills/calendar-dupe-check/SKILL.md and follow it; the Skill tool is unavailable in safe mode) to "
    "find and fix duplicate events, with these OVERRIDES for this unattended run: work on "
    "the DEV environment ONLY; keep the OFFICIAL source and drop the aggregator/curator "
    "copy; add fixes (a dupe_supersedes rule in data/dev/sources.json for a one-off, or an "
    "ADDITIVE keying change in src/scrapers/normalize.py PLUS a regression test in "
    "tests/test_dedupe.py for a whole class); run `make test-dedupe` and `make "
    "check-dupes ENV=dev` to confirm. Only those four files may change. Do NOT git commit, and do NOT deploy, promote, or run ANY "
    "ENV=prod command — leave your changes uncommitted in the working tree; a deterministic "
    "runner verifies and promotes to prod. Defer anything uncertain to the review queue. "
    "Print a one-line summary."
)


# What the agent may run: the make targets the skill's loop uses on DEV (deploy,
# the two finders, the dedupe/dupescan suites), read-only git, and the dedupe
# test file directly. Read/Glob/Grep are read-only; Edit(path) covers Edit AND
# Write, so these four paths are the only files it can change (= dupes_gate.
# AGENT_WRITABLE). One space-joined argument.
AGENT_ALLOWED_TOOLS = " ".join((
    "Read", "Glob", "Grep", "Skill(calendar-dupe-check)",
    *(f"Edit({p})" for p in dupes_gate.AGENT_WRITABLE),
    "Bash(make deploy ENV=dev:*)",
    "Bash(make dupe-scan ENV=dev:*)",
    "Bash(make dupe-scan-dry ENV=dev:*)",
    "Bash(make check-dupes ENV=dev:*)",
    "Bash(make test-dedupe:*)",
    "Bash(make test-dupescan:*)",
    "Bash(.venv/bin/python tests/test_dedupe.py:*)",
    "Bash(git status:*)",
    "Bash(git diff:*)",
    # let it undo its own rule change without hand-editing it back
    *(f"Bash(git checkout -- {p})" for p in ("src/scrapers/normalize.py", "tests/test_dedupe.py")),
))


def build_agent_cmd():
    # Pin to Sonnet, same call as dupes_scan.py's: this agent applies a narrow,
    # well-specified edit (a supersede rule or an additive keying change + test)
    # behind a deterministic gate that rolls the whole run back if the suite or
    # the audit fails, so it does not need the CLI's (Opus) default. Measured
    # 2026-09-21 on CLI 2.1.274 with these exact flags: the harness this agent
    # boots with is ~58K input tokens before it does anything, which cost $0.499
    # on the default and $0.187 on Sonnet — a ~62% cut on every turn of a run
    # that can go 40 minutes.
    #
    # --safe-mode (added 2026-11-19) keeps ~/.claude/CLAUDE.md + memory out of the
    # context; it also drops the skill LISTING, so AGENT_PROMPT names the SKILL.md
    # path and the agent Reads it directly.
    #
    # ⚠ THE HARNESS STAYS. dupes_scan.py's LEAN_ARGS are WRONG here and were
    # deliberately not applied: this is a real agent that reads the repo, edits
    # it and runs the suite, and `--setting-sources ""` was MEASURED to strip
    # `calendar-dupe-check` (and `curate`) out of the skill list — AGENT_PROMPT's one
    # instruction is to use that skill. `--tools ""` would take away the tools
    # it needs.
    #
    # LEAST PRIVILEGE. The agent reads scraped (untrusted) event text, so it gets
    # exactly the commands the skill + AGENT_PROMPT call for and nothing else:
    # `dontAsk` denies anything not pre-approved (no prompt, no acceptEdits
    # blanket), Edit rules scope every file write (Write included) to the four
    # files a fix may touch, and --strict-mcp-config drops MCP servers (the
    # account's mail/drive connectors have no place in this run). The runner's
    # file-scope gate (dupes_gate.out_of_scope) re-checks the result regardless.
    return [(resolve_claude() or CLAUDE_FALLBACK), "-p", AGENT_PROMPT,
            "--model", "claude-sonnet-5",
            "--permission-mode", "dontAsk",
            "--strict-mcp-config",
            "--safe-mode",
            "--allowedTools", AGENT_ALLOWED_TOOLS]


def _heal_lock():
    """Clear a stale .git/index.lock before the job's git writes (see
    scrapers.util.heal_stale_index_lock). A fresh or in-use lock is left alone."""
    heal_stale_index_lock(REPO, print)


def _clean_env():
    e = dict(os.environ)
    e.pop("ASTORIA_BASE", None)
    e.pop("ASTORIA_DATA", None)
    return e


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO, env=_clean_env())
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def summarize(action, n, detail=""):
    if action == "ok":
        return f"dupes: verified fix committed ({n} file(s)); prod updated"
    if action == "scope":
        return ("dupes: ROLLED BACK — agent changed files outside its allow-list: "
                + (detail or "?"))
    if action == "rollback":
        return "dupes: ROLLED BACK — a gate failed; dev+prod restored to pre-run"
    if action == "abort":
        return "dupes: aborted — working tree dirty at start; nothing run"
    return "dupes: no confident duplicates to fix"


# A successful/quiet run is a healthy heartbeat ("up"); a rollback or a dirty-tree
# abort needs a human ("down"). noop MUST push up — most days find nothing, and the
# push monitor would otherwise go DOWN after its window on a string of quiet days.
# An out-of-scope edit ("scope") is a rollback too, and the loudest kind.
KUMA_STATUS_BY_ACTION = {"ok": "up", "noop": "up", "rollback": "down", "abort": "down", "scope": "down"}


GEOCACHE_MSG = "chore(data): geocode cache growth (dupes job)"


def _notify(msg, status):
    try:
        from notify import push
        push(msg, status)
    except Exception:  # noqa: BLE001 — a status push must never fail the job
        pass


def _finish(action, n=0, detail=""):
    msg = summarize(action, n, detail)
    print(msg)
    _notify(msg, KUMA_STATUS_BY_ACTION.get(action, "up"))
    return 0


def main(argv):
    if "--dry-run" in argv:
        dupes_gate.deploy(_run, "dev")
        print(_run(["make", "dupe-scan-dry", "ENV=dev"])[1])
        print(_run(["make", "check-dupes", "ENV=dev"])[1])
        return 0

    _heal_lock()
    if dupes_gate.dirty_tree(_run):
        return _finish("abort")

    dupes_gate.deploy(_run, "dev")
    dupes_gate.deploy(_run, "prod")
    # Capture HEAD only after the baseline deploys: each refresh may auto-commit
    # geocode-cache growth, and those commits are not the agent's work.
    head = dupes_gate.git_head(_run)
    before_dev = dupes_gate.event_count(DEV_COMMUNITIES)
    before_prod = dupes_gate.event_count(PROD_COMMUNITIES)
    # Baseline the audit BEFORE the agent runs: the gate asks whether this change
    # added a duplicate, not whether the board is empty (see dupes_gate.no_new_dupes).
    before_dev_dupes = dupes_gate.audit_clusters(_run, "dev", DEV_DUPE_REPORT)
    before_prod_dupes = dupes_gate.audit_clusters(_run, "prod", PROD_DUPE_REPORT)

    proc = subprocess.run(build_agent_cmd(), capture_output=True, text=True,
                          timeout=AGENT_TIMEOUT, cwd=REPO, env=_clean_env())
    with open(DUPES_JOB_LOG, "w", encoding="utf-8") as fh:
        fh.write((proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or ""))

    if dupes_gate.new_commits_since(_run, head):        # agent shouldn't commit; normalize if it did
        dupes_gate.soft_reset(_run, head)
    if not dupes_gate.dirty_tree(_run):
        return _finish("noop")
    # Only geocode-cache growth from the agent's own dev deploys: not a fix.
    if dupes_gate.only_runner_changes(dupes_gate.changed_paths(_run)):
        _heal_lock()
        dupes_gate.commit_paths(_run, GEOCACHE_MSG, allowed=dupes_gate.RUNNER_WRITABLE)
        return _finish("noop")

    # file-scope gate: before ANY deploy or commit, the run may only have changed
    # the agent's allow-list (+ the runner's own geocode-cache growth)
    stray = dupes_gate.out_of_scope(dupes_gate.changed_paths(_run))
    if stray:
        dupes_gate.rollback(_run, head)
        return _finish("scope", detail=", ".join(stray))

    # verify DEV
    dupes_gate.deploy(_run, "dev")
    if not dupes_gate.gate(dupes_gate.tests_green(_run),
                     dupes_gate.no_new_dupes(before_dev_dupes,
                                       dupes_gate.audit_clusters(_run, "dev", DEV_DUPE_REPORT)),
                     before_dev - dupes_gate.event_count(DEV_COMMUNITIES), MAX_EVENT_DROP):
        dupes_gate.rollback(_run, head)
        return _finish("rollback")

    # promote PROD (rules copy dev->prod; code is shared src/ picked up by deploy)
    dupes_gate.promote_sources(_run)
    dupes_gate.deploy(_run, "prod")
    if not dupes_gate.gate(True,
                     dupes_gate.no_new_dupes(before_prod_dupes,
                                       dupes_gate.audit_clusters(_run, "prod", PROD_DUPE_REPORT)),
                     before_prod - dupes_gate.event_count(PROD_COMMUNITIES), MAX_EVENT_DROP):
        dupes_gate.rollback(_run, head)
        return _finish("rollback")

    _heal_lock()
    n = dupes_gate.commit_paths(_run, COMMIT_MSG)       # commit only after BOTH envs verified
    return _finish("ok", n)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
