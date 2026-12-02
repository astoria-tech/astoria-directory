"""Tests for scrapers.util's stale .git/index.lock self-heal, which every timer
auto-commit (refresh.commit_geocache, discover.commit_finds, the dupes job's
commits) runs first. On 2026-10-16 a zero-byte index.lock left by a dead git
blocked every one of those commits for six days.

Offline: the decision logic is pure; the end-to-end cases use a throwaway repo in
/tmp with an injected clock and git-running flag.
Run: .venv/bin/python tests/test_git_lock.py
"""
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.util import STALE_LOCK_SECS, _git_running_in, heal_stale_index_lock, stale_lock_action


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


# --- the decision ---------------------------------------------------------------
OLD, FRESH = STALE_LOCK_SECS + 1, 30
check("old lock + no git running -> remove", stale_lock_action(True, OLD, False) == "remove")
check("fresh lock -> keep", stale_lock_action(True, FRESH, False) == "keep")
check("old lock but git running -> keep", stale_lock_action(True, OLD, True) == "keep")
check("unknown age -> keep", stale_lock_action(True, None, False) == "keep")
check("no lock -> nothing to do", stale_lock_action(False, None, False) == "none")
check("threshold is at least a few minutes", STALE_LOCK_SECS >= 300)

# --- end to end on a temp repo ----------------------------------------------------
tmp = tempfile.mkdtemp(prefix="gitlock-")
subprocess.run(["git", "init", "-q", tmp], check=True)
lock = os.path.join(tmp, ".git", "index.lock")
logged = []


def make_lock(age):
    open(lock, "w").close()                      # zero-byte, like the real one
    t = time.time() - age
    os.utime(lock, (t, t))


make_lock(OLD)
check("an old lock with no git running is removed",
      heal_stale_index_lock(tmp, logged.append, git_running=False) == "remove"
      and not os.path.exists(lock))
check("the removal is logged loudly", any("STALE GIT LOCK REMOVED" in m for m in logged))

make_lock(FRESH)
check("a fresh lock is kept",
      heal_stale_index_lock(tmp, logged.append, git_running=False) == "keep"
      and os.path.exists(lock))

make_lock(OLD)
check("an old lock is kept while git runs in the repo",
      heal_stale_index_lock(tmp, logged.append, git_running=True) == "keep"
      and os.path.exists(lock))
os.remove(lock)

check("no lock is a no-op", heal_stale_index_lock(tmp, logged.append) == "none")
check("outside a repo is a no-op", heal_stale_index_lock("/", logged.append) == "none")

# --- the /proc probe sees a real git process in the repo ---------------------------
# `git cat-file --batch` blocks on stdin, so it stays alive while we look.
p = subprocess.Popen(["git", "cat-file", "--batch"], cwd=tmp,
                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
try:
    time.sleep(0.2)
    check("a git process in the repo is detected", _git_running_in(tmp))
finally:
    p.stdin.close()
    p.wait(timeout=10)
check("no git process in the repo afterwards", not _git_running_in(tmp))

subprocess.run(["rm", "-rf", tmp], check=True)
print("\nall git-lock tests passed")
