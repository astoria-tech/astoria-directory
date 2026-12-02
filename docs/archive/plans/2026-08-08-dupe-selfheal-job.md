# Self-healing Duplicate Job Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Turn the existing interactive `calendar-dupe-check` skill into a daily unattended job — a headless agent runs the skill on DEV and pushes confident fixes to PROD, wrapped in a deterministic safety backstop (re-verify tests + audit + event-count sanity; roll back the whole run if any gate fails).

**Architecture:** Reuse, don't duplicate. The intelligence already lives in `.claude/skills/calendar-dupe-check/SKILL.md` (find → resolve rule-first/supersede-fallback → confidence-gate → prod push → defer ambiguous to `dupe_review_queue.json`). This adds only: (1) a headless **runner** that invokes that skill via `claude -p`; (2) a **deterministic backstop** — snapshot git HEAD + prod event count, run the agent, then independently re-run the test suite + `check-dupes ENV=prod` + a sanity bound on event-count drop, and `git reset --hard` + redeploy both envs if anything fails; (3) a **daily systemd timer**; (4) optional uptime-kuma notify.

**Tech Stack:** Python 3 stdlib, the `claude` CLI (headless, same auth path as `discover`/`dupe-scan`), systemd timer, Make.

## Global Constraints

- **Reuse the `calendar-dupe-check` skill** as the agent's instructions — do not fork its logic. (discovery 2026-08-08)
- **Runtime stays LLM-free**; the LLM only edits rules/code offline. (spec)
- **Dev-first, prod-on-green.** The skill's own confidence gate governs prod; the runner is an independent backstop that rolls back a bad run. (spec)
- **Nothing survives a red suite.** Backstop re-runs `test-dedupe` + `test-dupescan`; red → full rollback. (spec)
- **Sanity bound:** if published prod event count drops by more than `SANITY_MAX_DROP = 8` in one run, roll back — a large drop means an over-aggressive change, not a dup fix.
- **No new pip deps**; reuse the existing `.venv`. Paths via `scrapers/paths.py`.

---

### Task 1: Backstop gate logic (pure, injectable)

**Files:**
- Create: `src/dupes_orch.py`
- Test: `src/scripts/test_dupes_orch.py`

**Interfaces** (every fn takes `run` = `callable(list[str]) -> (rc:int, stdout:str)` so tests inject a fake):
- `git_head(run) -> str`
- `new_commits_since(run, head) -> list[str]`
- `tests_green(run) -> bool` — runs `make test-dedupe` then `make test-dupescan`; True iff both rc==0.
- `prod_clean(run) -> bool` — `make check-dupes ENV=prod`; True iff "no suspected residual" in output.
- `event_count(communities_path) -> int` — dated events in a communities.json (missing → 0).
- `rollback(run, head) -> None` — `git reset --hard <head>`, then `make deploy ENV=dev` and `make deploy ENV=prod`.
- `decide(tests_ok, prod_ok, count_drop, sanity_max, new_commits) -> "ok" | "rollback" | "noop"` — the whole gate policy in one pure function.

- [ ] **Step 1: Write failing test** `src/scripts/test_dupes_orch.py`:

```python
import os, sys, json, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dupes_orch import decide, tests_green, prod_clean, new_commits_since, event_count

def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name); assert cond, name

# decide(): the gate policy
check("no commits -> noop", decide(True, True, 0, 8, []) == "noop")
check("green+clean+small-drop+commits -> ok", decide(True, True, 2, 8, ["a"]) == "ok")
check("red suite -> rollback", decide(False, True, 2, 8, ["a"]) == "rollback")
check("prod still dirty -> rollback", decide(True, False, 2, 8, ["a"]) == "rollback")
check("oversized drop -> rollback", decide(True, True, 9, 8, ["a"]) == "rollback")

def fake(mapping):
    def run(cmd):
        key = " ".join(cmd)
        for frag, val in mapping.items():
            if frag in key: return val
        return (0, "")
    return run

check("tests_green true when both pass",
      tests_green(fake({"test-dedupe": (0, "ok"), "test-dupescan": (0, "ok")})) is True)
check("tests_green false on a red target",
      tests_green(fake({"test-dedupe": (0, "ok"), "test-dupescan": (1, "FAIL")})) is False)
check("prod_clean true on no-residual",
      prod_clean(fake({"check-dupes": (0, "no suspected residual duplicates")})) is True)
check("prod_clean false on clusters",
      prod_clean(fake({"check-dupes": (0, "2 suspected duplicate cluster(s)")})) is False)
check("new_commits splits lines", new_commits_since(fake({"rev-list": (0, "a\nb\n")}), "H") == ["a", "b"])

with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
    json.dump({"events": [{"date": "2026-08-08"}, {"date": None}, {"date": "2026-08-09"}]}, fh); p = fh.name
check("event_count counts dated only", event_count(p) == 2)
check("event_count missing -> 0", event_count("/nope.json") == 0)
os.unlink(p)
print("\nall dupes_orch tests passed")
```

- [ ] **Step 2: Run, verify fail.** `.venv/bin/python src/scripts/test_dupes_orch.py` → `No module named 'dupes_orch'`.

- [ ] **Step 3: Implement** `src/dupes_orch.py`:

```python
"""Deterministic backstop + gate policy for the self-healing dupe job, kept apart from
I/O so the part that must be right is pure and unit-tested. Every fn takes `run`, a
callable(list[str]) -> (rc, stdout)."""
import json
import os

TEST_TARGETS = ["test-dedupe", "test-dupescan"]


def git_head(run):
    return run(["git", "rev-parse", "HEAD"])[1].strip()


def new_commits_since(run, head):
    out = run(["git", "rev-list", f"{head}..HEAD"])[1].strip()
    return [c for c in out.splitlines() if c]


def tests_green(run):
    return all(run(["make", t])[0] == 0 for t in TEST_TARGETS)


def prod_clean(run):
    return "no suspected residual" in run(["make", "check-dupes", "ENV=prod"])[1]


def event_count(communities_path):
    if not os.path.exists(communities_path):
        return 0
    with open(communities_path, encoding="utf-8") as fh:
        return sum(1 for e in json.load(fh).get("events", []) if e.get("date"))


def rollback(run, head):
    run(["git", "reset", "--hard", head])
    run(["make", "deploy", "ENV=dev"])
    run(["make", "deploy", "ENV=prod"])


def decide(tests_ok, prod_ok, count_drop, sanity_max, new_commits):
    if not new_commits:
        return "noop"
    if not tests_ok or not prod_ok or count_drop > sanity_max:
        return "rollback"
    return "ok"
```

- [ ] **Step 4: Run, verify pass.** `.venv/bin/python src/scripts/test_dupes_orch.py` → `all dupes_orch tests passed`.

- [ ] **Step 5: Commit.**
```bash
git add src/dupes_orch.py src/scripts/test_dupes_orch.py
git commit -m "feat(dupes): pure backstop gate-policy for the self-healing job"
```

---

### Task 2: The runner — `dupes_job.py`

**Files:**
- Modify: `src/scrapers/paths.py` (add `DUPES_JOB_LOG`)
- Create: `src/dupes_job.py`
- Test: `src/scripts/test_dupes_job.py`

**Interfaces:**
- Consumes: `dupes_orch` (all), `scrapers.paths.{COMMUNITIES_PROD?, DUPES_JOB_LOG}`. (Prod communities path: `dist/prod/data/communities.json` — resolve relative to repo, not the dev DATA.)
- Produces:
  - `build_agent_cmd() -> list[str]` — the `claude -p` invocation carrying `DRIVER` (below), headless edit+bash.
  - `summarize(action, new_commits) -> str`
  - `main(argv) -> int` — `--dry-run` runs finders only; full run = snapshot → agent → backstop → act → notify.

- [ ] **Step 1: Add path.** In `src/scrapers/paths.py` near `DUPE_SCAN_*`:
```python
DUPE_FIX_PROMPT = None  # (reserved; the job reuses the calendar-dupe-check skill, no prompt file)
DUPES_JOB_LOG = os.path.join(DATA, "dupes_job.log")
```

- [ ] **Step 2: Write failing test** `src/scripts/test_dupes_job.py`:
```python
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dupes_job import build_agent_cmd, summarize

def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name); assert cond, name

cmd = build_agent_cmd()
check("runs claude -p", cmd[0].endswith("claude") and "-p" in cmd)
check("non-interactive permission mode", any("permission-mode" in c for c in cmd))
check("driver names the skill", any("calendar-dupe-check" in c for c in cmd))
check("promote summary mentions prod", "prod" in summarize("ok", ["a", "b"]).lower())
check("rollback summary is loud", "roll" in summarize("rollback", ["a"]).lower())
check("noop summary quiet", "no dup" in summarize("noop", []).lower())
print("\nall dupes_job tests passed")
```

- [ ] **Step 3: Run, verify fail.** `.venv/bin/python src/scripts/test_dupes_job.py` → `No module named 'dupes_job'`.

- [ ] **Step 4: Implement** `src/dupes_job.py`:
```python
"""Runner for the daily self-healing dupe job. Invokes the interactive
`calendar-dupe-check` skill HEADLESS on this repo, then applies a deterministic
backstop: re-verify tests + prod audit + an event-count sanity bound, and roll the
whole run back (git reset + redeploy) if any gate fails. `--dry-run` runs the finders
only and changes nothing."""
import os
import shutil
import subprocess
import sys

import dupes_orch as orch
from scrapers.paths import DUPES_JOB_LOG

AGENT_TIMEOUT = 60 * 40
SANITY_MAX_DROP = 8
PROD_COMMUNITIES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "dist", "prod", "data", "communities.json")

DRIVER = (
    "Use the calendar-dupe-check skill (.claude/skills/calendar-dupe-check/SKILL.md) "
    "and follow it exactly to find and fix duplicate events. Default ENV is dev; follow "
    "the skill's confidence gate to push only test-green, unambiguous fixes to prod and "
    "defer anything uncertain to the review queue. Keep the OFFICIAL source, drop the "
    "aggregator/curator copy. When finished, print a one-line summary of what changed."
)


def _resolve_claude():
    return shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")


def build_agent_cmd():
    return [_resolve_claude(), "-p", DRIVER,
            "--permission-mode", "acceptEdits",
            "--allowedTools", "Bash", "Edit", "Read", "Write"]


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def summarize(action, new_commits):
    if action == "ok":
        return f"dupes: {len(new_commits)} fix commit(s) verified; prod updated"
    if action == "rollback":
        return "dupes: ROLLED BACK — a backstop gate failed; dev+prod restored"
    return "dupes: no confident duplicates to fix"


def _notify(msg):
    try:
        from notify import push
        push(msg)
    except Exception:
        pass


def main(argv):
    if "--dry-run" in argv:
        _run(["make", "deploy", "ENV=dev"])
        print(_run(["make", "dupe-scan-dry", "ENV=dev"])[1])
        print(_run(["make", "check-dupes", "ENV=dev"])[1])
        return 0

    head = orch.git_head(_run)
    _run(["make", "deploy", "ENV=prod"])
    before = orch.event_count(PROD_COMMUNITIES)

    proc = subprocess.run(build_agent_cmd(), capture_output=True, text=True, timeout=AGENT_TIMEOUT)
    with open(DUPES_JOB_LOG, "w", encoding="utf-8") as fh:
        fh.write((proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or ""))

    _run(["make", "deploy", "ENV=prod"])            # reflect whatever the agent pushed
    after = orch.event_count(PROD_COMMUNITIES)
    new_commits = orch.new_commits_since(_run, head)
    action = orch.decide(orch.tests_green(_run), orch.prod_clean(_run),
                         before - after, SANITY_MAX_DROP, new_commits)
    if action == "rollback":
        orch.rollback(_run, head)

    msg = summarize(action, new_commits)
    print(msg)
    if action != "noop":
        _notify(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

- [ ] **Step 5: Run, verify pass.** `.venv/bin/python src/scripts/test_dupes_job.py` → `all dupes_job tests passed`.

- [ ] **Step 6: Commit.**
```bash
git add src/scrapers/paths.py src/dupes_job.py src/scripts/test_dupes_job.py
git commit -m "feat(dupes): headless runner wrapping the calendar-dupe-check skill + backstop"
```

---

### Task 3: uptime-kuma notify

**Files:** Create `src/notify.py`, Test `src/scripts/test_notify.py`. Modify `.gitignore`.

- [ ] **Step 1: Failing test** `src/scripts/test_notify.py`:
```python
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import notify
def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name); assert cond, name
os.environ.pop("KUMA_PUSH_URL", None)
check("push no-op when unset", notify.push("hi") is False)
print("\nall notify tests passed")
```

- [ ] **Step 2: Run, verify fail.** `.venv/bin/python src/scripts/test_notify.py` → `No module named 'notify'`.

- [ ] **Step 3: Implement** `src/notify.py`:
```python
"""Optional one-line status push to the fleet's uptime-kuma. No-op unless KUMA_PUSH_URL
is set (gitignored .notify.env), so it never breaks a run that lacks the URL."""
import os
import urllib.parse
import urllib.request


def push(msg):
    url = os.environ.get("KUMA_PUSH_URL")
    if not url:
        return False
    try:
        urllib.request.urlopen(f"{url}?status=up&msg={urllib.parse.quote(msg[:200])}", timeout=10)
        return True
    except Exception:
        return False
```

- [ ] **Step 4: Run, verify pass.** `.venv/bin/python src/scripts/test_notify.py` → `all notify tests passed`.

- [ ] **Step 5:** Add `.notify.env` to `.gitignore` (if not already covered).

- [ ] **Step 6: Commit.**
```bash
git add src/notify.py src/scripts/test_notify.py .gitignore
git commit -m "feat(dupes): optional uptime-kuma notify"
```

---

### Task 4: Makefile targets

**Files:** Modify `Makefile`.

- [ ] **Step 1:** After the `dupe-scan` block add:
```makefile
.PHONY: dupes-job
dupes-job: ## Daily self-healing dupe job (headless agent on dev, backstop gates prod)
	$(TOOL) src/dupes_job.py

.PHONY: dupes-job-dry
dupes-job-dry: ## Dry-run: refresh dev + run both finders, change/deploy nothing
	$(TOOL) src/dupes_job.py --dry-run

.PHONY: test-dupes
test-dupes: ## Unit tests for the dupe-job (orch, runner, notify)
	$(PY) src/scripts/test_dupes_orch.py
	$(PY) src/scripts/test_dupes_job.py
	$(PY) src/scripts/test_notify.py
```

- [ ] **Step 2: Run** `make test-dupes` → all three suites pass.

- [ ] **Step 3: Commit.**
```bash
git add Makefile
git commit -m "feat(dupes): make targets (dupes-job, dupes-job-dry, test-dupes)"
```

---

### Task 5: systemd timer + install + docs

**Files:** Create `systemd/astoria-calendar-dupes.{service,timer}`; Modify `Makefile` (`dupes-install`), `CLAUDE.md`.

- [ ] **Step 1:** `systemd/astoria-calendar-dupes.service`:
```ini
[Unit]
Description=Astoria calendar — daily self-healing duplicate job (dev agent, prod-on-green)
After=network-online.target

[Service]
Type=oneshot
User=@USER@
WorkingDirectory=@REPO_DIR@
ExecStart=/usr/bin/make dupes-job
TimeoutStartSec=3600
```

- [ ] **Step 2:** `systemd/astoria-calendar-dupes.timer`:
```ini
[Unit]
Description=Run the Astoria calendar self-healing dupe job daily

[Timer]
OnCalendar=*-*-* 05:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

- [ ] **Step 3:** Add to `Makefile`:
```makefile
.PHONY: dupes-install
dupes-install: ## Install + enable the daily dupe-job timer (sudo)
	sudo cp systemd/astoria-calendar-dupes.service systemd/astoria-calendar-dupes.timer /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl enable --now astoria-calendar-dupes.timer
```

- [ ] **Step 4:** In `CLAUDE.md`, under the scheduled-timers list, add a line for `astoria-calendar-dupes.timer` (daily 05:00; headless `calendar-dupe-check` skill on dev + deterministic prod backstop) and a short paragraph pointing at the spec.

- [ ] **Step 5: Validate.** `systemd-analyze verify systemd/astoria-calendar-dupes.service` → no errors.

- [ ] **Step 6: Commit.**
```bash
git add systemd/astoria-calendar-dupes.service systemd/astoria-calendar-dupes.timer Makefile CLAUDE.md
git commit -m "feat(dupes): daily systemd timer + install target + docs"
```

---

### Task 6: Verify + enable

- [ ] **Step 1:** `make test-dupes` and `.venv/bin/python src/scripts/test_dedupe.py` → all pass.
- [ ] **Step 2:** `make dupes-job-dry` → deploys dev, prints finder output, no git changes (`git status` clean).
- [ ] **Step 3 (supervised live run, optional before enabling):** `make dupes-job`; inspect `dist/dev/data/dupes_job.log`, `git log --oneline -8`, `make check-dupes ENV=prod`. If it misbehaves, `git reset --hard` to the pre-run commit + `make deploy ENV=dev ENV=prod`.
- [ ] **Step 4:** `make dupes-install`; `systemctl list-timers | grep dupes` confirms it's scheduled.
