"""LLM dupe finder — reports duplicate calendar events the deterministic dedupe
missed. Read-only: it writes a report, never mutates sources or the calendar.
Modeled on discover.py. Run via `make dupe-scan ENV=<env>` (needs a deployed dist).
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile

from scrapers.jsonextract import extract_json_array
from scrapers.paths import COMMUNITIES, DUPE_SCAN_RAW, DUPE_SCAN_REPORT, DUPES_PROMPT, ensure_data_dir
from scrapers.util import claude_child_env, resolve_claude

FIELDS = ("title", "community", "time", "url", "source_url")


def load_events():
    if not os.path.exists(COMMUNITIES):
        sys.exit(f"no communities.json at {COMMUNITIES} — run `make deploy ENV=<env>` first")
    return json.load(open(COMMUNITIES, encoding="utf-8"))["events"]


def upcoming_multi_event_dates(events, today):
    """date -> [events], keeping only dates >= today that have >= 2 events."""
    by_date = {}
    for ev in events:
        d = ev.get("date")
        if d and d >= today:
            by_date.setdefault(d, []).append(ev)
    return {d: evs for d, evs in by_date.items() if len(evs) >= 2}


def iso_week_chunks(by_date):
    """Group (date, events) items into per-ISO-week chunks, chronologically."""
    weeks = {}
    for d in sorted(by_date):
        wk = datetime.date.fromisoformat(d).isocalendar()[:2]
        weeks.setdefault(wk, []).append((d, by_date[d]))
    return [weeks[wk] for wk in sorted(weeks)]


def build_prompt(chunk):
    """Prompt template + an indexed JSON block of every event in the chunk."""
    rows, idx = [], 0
    for date, evs in chunk:
        for ev in evs:
            rows.append({"i": idx, "date": date, **{f: ev.get(f) for f in FIELDS}})
            idx += 1
    return open(DUPES_PROMPT, encoding="utf-8").read() + \
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n"


def parse_groups(raw):
    """Pull the JSON array of dup groups out of the model's text. [] if none."""
    return extract_json_array(raw)


# Replaces the Claude Code AGENT system prompt (and its cwd/env/git preamble).
# This call is text-in/JSON-out; none of the agent framing earns its tokens here.
LEAN_SYSTEM_PROMPT = (
    "You are a careful analyst of calendar data. Follow the user's instructions "
    "exactly and reply with the requested JSON and nothing else."
)

# The no-harness flags for a headless `claude -p` text call.
#
# A bare `claude -p` run from this repo inherits the WHOLE Claude Code harness:
# this project's CLAUDE.md, the fleet and machine CLAUDE.md above it, the memory
# files, the skill listing (this repo ships `curate` + `calendar-dupe-check`),
# hooks, MCP servers and every tool schema — to ask one question about a JSON
# array. Measured 2026-09-21 on CLI 2.1.274 against real chunks of the live dev
# artifact:
#
#   chunk 0 (42 KB of events)   77,951 -> 20,971 tokens   $0.299 -> $0.111
#   chunk 2 (11 KB)             62,734 ->  5,754 tokens   $0.213 -> $0.030
#   chunk 6 (2 KB)              58,482 ->  1,502 tokens   $0.191 -> $0.006
#
# The floor is the prompt itself, so the saving is largest on the small weeks —
# and most of the nine weekly chunks are small.
#
# Findings are unchanged. Both paths returned zero groups on every live chunk
# (the calendar is currently clean), so detection was checked against a POSITIVE
# control built by re-injecting the dropped halves of five real merges from
# dedupe_report.json: the lean path found all five groups on both of two runs,
# identical to the old path's best run (the old path's second run missed one).
#
#   --setting-sources ""       the load-bearing one: settings files are what pull
#                              in the CLAUDE.md / memory stack, not the prompt
#   --tools ""                 no tool schemas (this call needs none)
#   --disable-slash-commands   no skill listing
#   --strict-mcp-config        no MCP servers
#   --no-session-persistence   no per-call transcript under ~/.claude/projects
#
# NOT for dupes_job.py's agent, which needs its tools and this repo's own skill.
# And NOT `--bare`, which looks right but forces ANTHROPIC_API_KEY/apiKeyHelper
# auth — this Pi's CLI is on OAuth with no such key, so the job would stop
# authenticating at all.
LEAN_ARGS = [
    "--system-prompt", LEAN_SYSTEM_PROMPT,
    "--tools", "",
    "--setting-sources", "",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--safe-mode",              # no ~/.claude/CLAUDE.md or memory in context
]


def run_claude(prompt):
    claude = resolve_claude() or sys.exit("error: 'claude' CLI not found (PATH or ~/.local/bin)")
    # Pin to Sonnet: dupe-finding is a constrained classification task guarded by
    # the deterministic test gate + review queue, so it doesn't need the CLI's
    # (Opus) default — Sonnet is cheaper/faster with solid judgment on the
    # don't-over-merge calls.
    with tempfile.TemporaryDirectory(prefix="dupescan-") as cwd:
        proc = subprocess.run(
            [claude, "-p", "--model", "claude-sonnet-5", "--output-format", "text",
             *LEAN_ARGS],
            input=prompt, capture_output=True, text=True, timeout=1800,
            cwd=cwd, env=claude_child_env())
    if proc.returncode != 0:
        sys.exit(f"claude failed (rc={proc.returncode}): {proc.stderr.strip()[:200]}")
    with open(DUPE_SCAN_RAW, "w", encoding="utf-8") as fh:
        fh.write(proc.stdout)
    return proc.stdout


def _resolve_group(group, indexed):
    """Turn a model group (member indexes) into a report entry with full events."""
    model_indexes = [i for i in group.get("members", []) if i in indexed]
    if len(model_indexes) < 2:
        return None
    members = [indexed[i] for i in model_indexes]
    keep_model_idx = group.get("keep")
    # `keep` indexes into `members` (the resolved list) below, not the model's raw
    # member indexes — default to the first resolved member if the model's `keep`
    # wasn't among the resolved members (e.g. dropped for not being in `indexed`).
    keep = model_indexes.index(keep_model_idx) if keep_model_idx in model_indexes else 0
    return {
        "date": members[0].get("date"),
        "members": [{k: m.get(k) for k in ("date", *FIELDS)} for m in members],
        "keep": keep,
        "generalizable": bool(group.get("generalizable")),
        "reason": group.get("reason", ""),
    }


def main():
    dry = "--dry-run" in sys.argv
    from_raw = "--from-raw" in sys.argv
    events = load_events()

    if from_raw:                       # offline: reparse the last saved response
        groups = parse_groups(open(DUPE_SCAN_RAW, encoding="utf-8").read())
        found = [g for g in groups if isinstance(g, dict)]
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0

    by_date = upcoming_multi_event_dates(events, datetime.date.today().isoformat())
    chunks = iso_week_chunks(by_date)
    found = []
    for chunk in chunks:
        indexed, idx = {}, 0
        for date, evs in chunk:
            for ev in evs:
                indexed[idx] = {"date": date, **ev}
                idx += 1
        raw = run_claude(build_prompt(chunk))
        for g in parse_groups(raw):
            if isinstance(g, dict):
                entry = _resolve_group(g, indexed)
                if entry:
                    found.append(entry)

    print(f"found {len(found)} duplicate group(s) across {len(events)} events")
    if dry:
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0

    ensure_data_dir()
    json.dump({"ran_at": datetime.datetime.now().isoformat(timespec="seconds"),
               "scanned": len(events), "groups": found},
              open(DUPE_SCAN_REPORT, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print(f"wrote {DUPE_SCAN_REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
