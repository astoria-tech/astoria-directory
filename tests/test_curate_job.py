import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from curate_job import (
    AGENT_WRITABLE,
    COMMIT_PATHS,
    KUMA_STATUS_BY_ACTION,
    broken_by_run,
    build_agent_cmd,
    discovered,
    discovery_brief,
    discovery_due,
    discovery_line,
    reconfigured,
    report_status,
    summarize,
    summary_block,
    summary_line,
)
from scripts.curate_brief import open_queue_entries


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


cmd = build_agent_cmd()
tools = cmd[cmd.index("--allowedTools") + 1]
rules = re.findall(r"[\w.]+(?:\([^)]*\))?", tools)
check("dontAsk, no acceptEdits", cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
      and "acceptEdits" not in cmd)
check("no MCP, safe mode", "--strict-mcp-config" in cmd and "--safe-mode" in cmd)
check("no --bare / --setting-sources / --tools",
      not {"--bare", "--setting-sources", "--tools"} & set(cmd))
check("pinned to opus", cmd[cmd.index("--model") + 1] == "claude-opus-5")
check("no bare Bash/Edit/Write grant", not {"Bash", "Edit", "Write"} & set(rules))
check("edits scoped to the allow-list",
      sorted(t[5:-1] for t in rules if t.startswith("Edit(")) == sorted(AGENT_WRITABLE))
check("agent may only write data/dev", all(p.startswith("data/dev/") for p in AGENT_WRITABLE))
check("no src/ or tests/ writable", not any(p.startswith(("src/", "tests/")) for p in AGENT_WRITABLE))
check("no prod command pre-approved", "ENV=prod" not in tools and "promote" not in tools)
check("no arbitrary python", all(not t.startswith("Bash(.venv/bin/python -c") for t in rules)
      and "Bash(.venv/bin/python:*)" not in rules)
check("bash limited to make/git-read/the two scripts",
      all(t.startswith(("Bash(make ", "Bash(git status", "Bash(git diff", "Bash(git log", "Bash(git checkout -- data/dev/",
                        "Bash(.venv/bin/python src/scripts/curate_brief.py",
                        "Bash(.venv/bin/python src/scripts/probe_venues.py",
                        "Bash(.venv/bin/python src/scripts/render_probe.py"))
          for t in rules if t.startswith("Bash(")))
check("prompt forbids commit, prod, code edits, UA spoofing",
      all(s in cmd[2] for s in ("Never git commit", "ENV=prod", "Never edit code", "spoof")))
check("commit paths cover prod promotion", "data/prod/sources.json" in COMMIT_PATHS)

before = {"categories": [{"communities": [
    {"name": "A", "fetch": {"type": "ical", "url": "x"}},
    {"name": "B", "fetch": {"type": "manual"}}]}]}
after = {"categories": [{"communities": [
    {"name": "A", "fetch": {"type": "ical", "url": "y"}},
    {"name": "B", "fetch": {"type": "manual"}},
    {"name": "C", "fetch": {"type": "rss"}}]}]}
check("reconfigured finds changed fetch, ignores new source", reconfigured(before, after) == ["A"])
st = report_status({"sources": [{"name": "Q", "status": "error"}, {"name": "Q", "status": "ok"},
                                {"name": "A", "status": "ok"}]})
check("duplicate names: ok wins", st["Q"] == "ok")
check("ok -> empty on a re-configured source is a break",
      broken_by_run(["A"], {"A": "ok"}, {"A": "empty"}) == ["A"])
check("error -> error is not the run's fault", broken_by_run(["A"], {"A": "error"}, {"A": "error"}) == [])
check("error -> ok is a fix", broken_by_run(["A"], {"A": "error"}, {"A": "ok"}) == [])

out = "lots of work\nCURATE SUMMARY: fixed 2 sources\nFIXED:\n- a\nNEEDS A HUMAN: none\n"
check("summary line parsed", summary_line(out) == "fixed 2 sources")
check("summary block parsed", summary_block(out).startswith("CURATE SUMMARY:") and "NEEDS A HUMAN" in summary_block(out))
check("missing summary is empty", summary_line("nothing") == "" and summary_block("nothing") == "")
check("rollback is loud", "ROLLED BACK" in summarize("rollback") and KUMA_STATUS_BY_ACTION["rollback"] == "down")
check("noop and ok push up", KUMA_STATUS_BY_ACTION["noop"] == "up" and KUMA_STATUS_BY_ACTION["ok"] == "up")
check("timeout is down", KUMA_STATUS_BY_ACTION["timeout"] == "down")
check("summaries fit kuma's 200 chars", len(summarize("ok", 3, "x" * 500)) <= 200)

q = [{"date": "2026-12-01", "why_deferred": "UNCERTAIN — maybe"},
     {"date": "2026-12-01", "why_deferred": "NOT a duplicate — DO NOT merge"},
     {"date": "2026-11-01", "why_deferred": "UNCERTAIN — past"},
     {"date": "2026-12-02", "why_deferred": "UNCERTAIN", "ruled_on": "2026-11-29"}]
open_ = open_queue_entries(q, "2026-11-28")
check("only upcoming, unsettled, unruled queue entries are open",
      [e["index"] for e in open_] == [0])
import datetime as _dt
sun, mon = _dt.date(2026, 12, 6), _dt.date(2026, 12, 7)
check("discovery runs every night by default", discovery_due(sun) and discovery_due(mon))
check("CURATE_DISCOVER=never turns it off", not discovery_due(mon, "never") and discovery_due(mon, "always"))
dout = ("[2026-12-06T01:31:02] discover: model returned 3 candidate(s)\n"
        "[2026-12-06T01:31:02] discover:   + Astoria Knitters -> meetups\n"
        "[2026-12-06T01:31:02] discover:   + Ditmars Jazz Club -> arts\n"
        "[2026-12-06T01:31:02] discover:   - skip r/astoria (already tracked)\n")
check("finds are parsed from discover's log", discovered(dout) == ["Astoria Knitters -> meetups",
                                                                  "Ditmars Jazz Club -> arts"])
check("discovery line counts finds", discovery_line(0, dout).startswith("DISCOVER: 2 new unverified: Astoria Knitters"))
check("a failed discovery says so", discovery_line(1, "x\nKeyError: 'url'\n") == "DISCOVER: failed (rc=1) — KeyError: 'url'")
check("finds go into the agent prompt", "Ditmars Jazz Club" in discovery_brief(discovered(dout))
      and discovery_brief([]) == "")
check("agent is not handed discovery itself", "discover" not in tools)
check("agent prompt guards against Astoria, Oregon", "OREGON" in build_agent_cmd()[2])
print("test_curate_job: all ok")
