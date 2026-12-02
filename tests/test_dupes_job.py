import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import dupes_gate
from dupes_job import KUMA_STATUS_BY_ACTION, _clean_env, build_agent_cmd, summarize


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


cmd = build_agent_cmd()
check("runs claude -p", cmd[0].endswith("claude") and "-p" in cmd)
check("non-interactive permission mode denies the unapproved",
      cmd[cmd.index("--permission-mode") + 1] == "dontAsk")
check("no blanket acceptEdits", "acceptEdits" not in cmd)
check("no MCP servers", "--strict-mcp-config" in cmd)
tools = cmd[cmd.index("--allowedTools") + 1]
# The CLI splits on spaces OUTSIDE parentheses ("Bash(git status:*) Read").
rules = re.findall(r"[\w.]+(?:\([^)]*\))?", tools)
check("allowedTools is a single space-joined arg", " " in tools and "Read" in rules)
check("no bare Bash/Edit/Write grant", not {"Bash", "Edit", "Write"} & set(rules))
check("edits are scoped to exactly the gate's allow-list",
      sorted(t[5:-1] for t in rules if t.startswith("Edit(")) == sorted(dupes_gate.AGENT_WRITABLE))
check("bash is limited to make/git-read/test families",
      all(t.startswith(("Bash(make ", "Bash(git status", "Bash(git diff", "Bash(git checkout -- ", "Bash(.venv/bin/python tests/"))
          for t in rules if t.startswith("Bash(")))
check("no prod make target is pre-approved", "ENV=prod" not in tools)
check("the skill it is told to use is invocable", "Skill(calendar-dupe-check)" in tools)
check("driver names the skill", any("calendar-dupe-check" in c for c in cmd))
check("driver forbids prod + commit",
      any("NOT git commit" in c and "ENV=prod" in c for c in cmd))

# The agent is model-pinned (it ran on the CLI's Opus default for months because
# nobody chose one) — same model dupes_scan.py pins.
check("agent pins a model", "--model" in cmd and cmd[cmd.index("--model") + 1] == "claude-sonnet-5")

# ⚠ THE HARNESS MUST STAY. dupes_scan.py's LEAN_ARGS are correct for a text-in/
# JSON-out call and WRONG here: `--setting-sources ""` was measured to strip
# calendar-dupe-check (and curate) out of the skill list, and AGENT_PROMPT's one
# instruction is to use that skill; `--tools ""` would remove the Bash/Edit/Read/
# Write handed to it on the next line. Neither may be pasted in here later.
check("agent keeps its settings sources (the skill lives there)",
      "--setting-sources" not in cmd)
check("agent keeps its tool schemas", "--tools" not in cmd)
# --bare forces ANTHROPIC_API_KEY/apiKeyHelper auth; this Pi's CLI is on OAuth.
check("no --bare (this Pi has no API key)", "--bare" not in cmd)

check("ok summary mentions prod", "prod" in summarize("ok", 3).lower())
check("ok summary carries the real count", "3 file" in summarize("ok", 3))
check("scope summary names the stray files and says rolled back",
      "Makefile" in summarize("scope", 0, "Makefile") and "roll" in summarize("scope", 0).lower())
check("rollback summary is loud", "roll" in summarize("rollback", 0).lower())
check("abort summary explains dirty tree", "dirty" in summarize("abort", 0).lower())
check("noop summary quiet", "no confident" in summarize("noop", 0).lower())

os.environ["ASTORIA_BASE"] = "/x"
os.environ["ASTORIA_DATA"] = "/y"
env = _clean_env()
check("clean env strips ASTORIA_BASE/DATA",
      "ASTORIA_BASE" not in env and "ASTORIA_DATA" not in env)

check("ok + noop heartbeat up", KUMA_STATUS_BY_ACTION["ok"] == "up" and KUMA_STATUS_BY_ACTION["noop"] == "up")
check("rollback + abort heartbeat down", KUMA_STATUS_BY_ACTION["rollback"] == "down" and KUMA_STATUS_BY_ACTION["abort"] == "down")
check("an out-of-scope rollback needs a human", KUMA_STATUS_BY_ACTION["scope"] == "down")
print("\nall dupes_job tests passed")
