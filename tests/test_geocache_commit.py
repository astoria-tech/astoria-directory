"""Tests for refresh.commit_geocache — the refresh committing its own geocode-cache
growth so the 05:00 dupes job (which aborts on a dirty tree) still runs.

Offline: builds a throwaway git repo in /tmp and points refresh's CODE_ROOT/VENUES at it.
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import refresh


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


def git(repo, *args):
    return subprocess.run(("git",) + args, cwd=repo, capture_output=True, text=True)


def count_commits(repo):
    return int(git(repo, "rev-list", "--count", "HEAD").stdout.strip())


def make_repo(tmp):
    """A repo with a tracked venues.json and an unrelated tracked file, one commit in."""
    git(tmp, "init", "-q", "-b", "main")
    git(tmp, "config", "user.email", "t@t.t")
    git(tmp, "config", "user.name", "t")
    os.makedirs(os.path.join(tmp, "data", "dev"))
    write(os.path.join(tmp, "data", "dev", "venues.json"), '{"a": 1}\n')
    write(os.path.join(tmp, "other.txt"), "original\n")
    git(tmp, "add", "-A")
    git(tmp, "commit", "-q", "-m", "init")
    return os.path.join(tmp, "data", "dev", "venues.json")


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


LOGGED = []
refresh.log = LOGGED.append               # keep tests out of the real refresh log


def run(repo, venues, **env):
    """Call commit_geocache with refresh pointed at the temp repo."""
    old = (refresh.CODE_ROOT, refresh.VENUES)
    refresh.CODE_ROOT, refresh.VENUES = repo, venues
    for k, v in env.items():
        os.environ[k] = v
    try:
        refresh.commit_geocache()
    finally:
        for k in env:
            os.environ.pop(k, None)
        refresh.CODE_ROOT, refresh.VENUES = old


with tempfile.TemporaryDirectory() as tmp:
    venues = make_repo(tmp)

    # clean tree — nothing to commit
    run(tmp, venues)
    check("no commit when the cache is unchanged", count_commits(tmp) == 1)

    # opt-out honored even with real changes pending
    write(venues, '{"a": 1, "b": 2}\n')
    run(tmp, venues, ASTORIA_NO_AUTOCOMMIT="1")
    check("ASTORIA_NO_AUTOCOMMIT=1 skips the commit", count_commits(tmp) == 1)

    # the real case: cache grew, and unrelated work is dirty AND staged
    write(os.path.join(tmp, "other.txt"), "uncommitted human edit\n")
    write(os.path.join(tmp, "staged.txt"), "staged human work\n")
    git(tmp, "add", "staged.txt")
    run(tmp, venues)
    check("commits the cache growth", count_commits(tmp) == 2)

    files = git(tmp, "show", "--name-only", "--format=", "HEAD").stdout.split()
    check("the commit holds only venues.json", files == ["data/dev/venues.json"])

    porcelain = git(tmp, "status", "--porcelain").stdout
    check("unrelated dirty work is left alone", " M other.txt" in porcelain)
    check("unrelated staged work is left staged", "A  staged.txt" in porcelain)
    check("logged the commit", any("committed data/dev/venues.json" in m for m in LOGGED))

    # second run with no further growth is a no-op (no empty commits)
    run(tmp, venues)
    check("no empty commit on the next run", count_commits(tmp) == 2)

    # the real refresh runs from INSIDE a dist (CODE_ROOT = <repo>/dist/dev), so
    # the message must still name the repo-relative path, not ../../data/...
    dist = os.path.join(tmp, "dist", "dev")
    os.makedirs(dist)
    write(venues, '{"a": 1, "b": 2, "c": 3}\n')
    LOGGED.clear()
    run(dist, venues)
    subject = git(tmp, "log", "-1", "--format=%s").stdout.strip()
    check("run from a dist, the commit names the repo-relative path",
          subject == "chore(data): geocode cache growth (data/dev/venues.json)")
    check("run from a dist, the log names the repo-relative path",
          any(m.endswith("committed data/dev/venues.json") for m in LOGGED))

    # a venues.json outside version control (a dist copy) is ignored, not an error
    with tempfile.TemporaryDirectory() as other:
        loose = os.path.join(other, "venues.json")
        write(loose, "{}\n")
        run(tmp, loose)
        check("untracked cache path is skipped", count_commits(tmp) == 3)

print("\nall geocache-commit tests passed")
