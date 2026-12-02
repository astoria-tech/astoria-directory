"""Regression tests for the dupe-finder helpers (dupes_scan.py).
Run: .venv/bin/python tests/test_dupes_scan.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from dupes_scan import LEAN_ARGS, iso_week_chunks, parse_groups, upcoming_multi_event_dates


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


def e(date, title="X"):
    return {"date": date, "title": title, "community": "C",
            "time": None, "url": "u", "source_url": "s"}


# only future dates with >= 2 events survive
_events = [e("2026-08-01"), e("2026-08-01"), e("2026-08-02"),
           e("2020-01-01"), e("2020-01-01")]
_multi = upcoming_multi_event_dates(_events, "2026-07-26")
check("keeps future multi-event date", "2026-08-01" in _multi)
check("drops future single-event date", "2026-08-02" not in _multi)
check("drops past dates", "2020-01-01" not in _multi)

# ISO-week chunking groups same-week dates, splits across weeks
_chunks = iso_week_chunks({"2026-08-03": [e("2026-08-03")],      # Mon, wk 32
                           "2026-08-04": [e("2026-08-04")],      # Tue, wk 32
                           "2026-08-10": [e("2026-08-10")]})     # Mon, wk 33
check("two ISO weeks -> two chunks", len(_chunks) == 2)
check("same-week dates share a chunk",
      any(len(c) == 2 for c in _chunks) and any(len(c) == 1 for c in _chunks))

# tolerant JSON extraction
check("parses fenced JSON array",
      parse_groups('```json\n[{"members":[0,1]}]\n```') == [{"members": [0, 1]}])
check("parses array after prose",
      parse_groups('Sure! Here:\n[{"members":[2,3]}]') == [{"members": [2, 3]}])
check("garbage -> empty list", parse_groups("no json here") == [])

# The no-harness flags. `--setting-sources ""` is the load-bearing one: settings
# files are what pull in the CLAUDE.md / memory stack, and without it this call
# carried a flat ~57K tokens of harness (measured 2026-09-21, CLI 2.1.274).
# An empty-string VALUE is the point for --tools/--setting-sources, so check the
# pairs, not just the flag names.
def _pairs(argv):
    return {argv[i]: argv[i + 1] for i in range(len(argv) - 1)}


_lean = _pairs(LEAN_ARGS)
check("strips the settings sources (the CLAUDE.md/memory stack)",
      _lean.get("--setting-sources") == "")
check("strips the tool schemas (this call needs none)", _lean.get("--tools") == "")
check("replaces the agent system prompt", bool(_lean.get("--system-prompt")))
for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
    check(f"carries {flag}", flag in LEAN_ARGS)
# --bare forces ANTHROPIC_API_KEY/apiKeyHelper auth; this Pi's CLI is on OAuth,
# so it would stop authenticating rather than get cheaper.
check("no --bare (this Pi has no API key)", "--bare" not in LEAN_ARGS)

print("all dupes_scan tests passed")
