import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from dupes_gate import (
    AGENT_WRITABLE,
    COMMIT_PATHS,
    RUNNER_WRITABLE,
    audit_clusters,
    changed_paths,
    commit_paths,
    dirty_tree,
    dupe_clusters,
    event_count,
    gate,
    hard_reset,
    new_commits_since,
    no_new_dupes,
    out_of_scope,
    rollback,
    soft_reset,
    tests_green,
)


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


# gate(): the keep-or-not policy
check("gate keeps on green+clean+small-drop", gate(True, True, 2, 8) is True)
check("gate rejects a red suite", gate(False, True, 2, 8) is False)
check("gate rejects a dirty audit", gate(True, False, 2, 8) is False)
check("gate rejects an oversized drop", gate(True, True, 9, 8) is False)


def fake(mapping):
    def run(cmd):
        key = " ".join(cmd)
        for frag, val in mapping.items():
            if frag in key:
                return val
        return (0, "")
    return run


check("tests_green true when both pass",
      tests_green(fake({"test-dedupe": (0, "ok"), "test-dupescan": (0, "ok")})) is True)
check("tests_green false on a red target",
      tests_green(fake({"test-dedupe": (0, "ok"), "test-dupescan": (1, "FAIL")})) is False)
# The audit gate. check-dupes always surfaces some standing false positives, so
# the question is "did this add one?", never "is the board empty?" — the latter is
# unsatisfiable and rolled back every real fix (2026-08-30, 2026-09-01).
check("no_new_dupes keeps a fix that clears a cluster", no_new_dupes(3, 2) is True)
check("no_new_dupes keeps a fix that leaves false positives standing",
      no_new_dupes(2, 2) is True)
check("no_new_dupes rejects a change that adds a duplicate", no_new_dupes(2, 3) is False)
check("no_new_dupes tolerates a board that is never empty", no_new_dupes(1, 1) is True)

with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
    json.dump({"clusters": [{"a": 1}, {"b": 2}], "scanned": 340}, fh)
    _dp = fh.name
check("dupe_clusters counts clusters", dupe_clusters(_dp) == 2)
check("dupe_clusters missing -> 0", dupe_clusters("/nope.json") == 0)

_rec = []
check("audit_clusters runs check-dupes for the env then reads the report",
      audit_clusters(lambda c: (_rec.append(" ".join(c)), (0, ""))[1], "prod", _dp) == 2
      and _rec == ["make check-dupes ENV=prod"])
os.unlink(_dp)
check("dirty_tree true when porcelain nonempty",
      dirty_tree(fake({"status --porcelain": (0, " M data/dev/sources.json\n")})) is True)
check("dirty_tree false when clean",
      dirty_tree(fake({"status --porcelain": (0, "")})) is False)
check("new_commits splits lines", new_commits_since(fake({"rev-list": (0, "a\nb\n")}), "H") == ["a", "b"])


# command builders issue the right git/make in order
class Rec:
    def __init__(self):
        self.calls = []
    def __call__(self, cmd):
        self.calls.append(" ".join(cmd))
        return (0, "")


class RecStatus(Rec):
    """A Rec whose `git status` reports `porcelain`."""
    def __init__(self, porcelain):
        super().__init__()
        self.porcelain = porcelain
    def __call__(self, cmd):
        super().__call__(cmd)
        return (0, self.porcelain if cmd[:2] == ["git", "status"] else "")


r = RecStatus(" M data/dev/sources.json\0 M data/prod/sources.json\0"
              "?? data/dev/dupe_review_queue.json\0")
n = commit_paths(r, "msg here")
check("commit_paths stages + commits only the changed allowed paths, never -A",
      r.calls[1:] == [
          "git add -A -- data/dev/sources.json data/dev/dupe_review_queue.json data/prod/sources.json",
          "git commit -m msg here -- data/dev/sources.json data/dev/dupe_review_queue.json "
          "data/prod/sources.json"])
check("commit_paths reports how many files it committed", n == 3)
check("no bare `git add -A` anywhere", "git add -A" not in r.calls)
r = RecStatus(" M Makefile\0")
check("commit_paths commits nothing when no allowed path changed",
      commit_paths(r, "m") == 0 and not any("commit" in c for c in r.calls))
check("commit paths = agent + runner + promoted prod sources",
      set(COMMIT_PATHS) == {*AGENT_WRITABLE, *RUNNER_WRITABLE, "data/prod/sources.json"})

# --- file-scope gate: what the unattended agent may change ------------------
porcelain = ("M  src/scrapers/normalize.py\0 M tests/test_dedupe.py\0"
             "?? data/dev/dupe_review_queue.json\0 M data/dev/venues.json\0")
paths = changed_paths(fake({"status --porcelain": (0, porcelain)}))
check("changed_paths reads staged, unstaged and untracked entries",
      paths == ["data/dev/dupe_review_queue.json", "data/dev/venues.json",
                "src/scrapers/normalize.py", "tests/test_dedupe.py"])
check("an in-scope run passes the gate", out_of_scope(paths) == [])
check("geocode-cache growth from the runner's deploys is in scope",
      out_of_scope(["data/dev/venues.json", "data/prod/venues.json"]) == [])
check("anything else is out of scope",
      out_of_scope(["src/scrapers/normalize.py", "Makefile", ".claude/skills/x/SKILL.md"])
      == [".claude/skills/x/SKILL.md", "Makefile"])
check("prod sources are not the agent's to touch (only promote writes them)",
      out_of_scope(["data/prod/sources.json"]) == ["data/prod/sources.json"])
renamed = changed_paths(fake({"status --porcelain": (
    0, "R  tests/test_dedupe.py\0src/evil.py\0")}))
check("a rename reports both sides, so it can't launder a path",
      renamed == ["src/evil.py", "tests/test_dedupe.py"]
      and out_of_scope(renamed) == ["src/evil.py"])
odd = changed_paths(fake({"status --porcelain": (0, '?? dir with space/a "b".py\0')}))
check("odd file names come through verbatim (NUL-separated)", odd == ['dir with space/a "b".py'])
check("changed_paths asks git for every untracked file, not just its directory",
      "--untracked-files=all" in (lambda rec: (changed_paths(rec), rec.calls[0])[1])(Rec()))
r = Rec()
hard_reset(r, "H0")
check("hard_reset resets hard then cleans", r.calls == ["git reset --hard H0", "git clean -fd"])
r = Rec()
soft_reset(r, "H0")
check("soft_reset is a soft reset", r.calls == ["git reset --soft H0"])
r = Rec()
rollback(r, "H0")
check("rollback = hard reset + clean + redeploy both envs",
      r.calls == ["git reset --hard H0", "git clean -fd",
                  "make deploy ENV=dev", "make deploy ENV=prod"])

with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
    json.dump({"events": [{"date": "2026-08-08"}, {"date": None}, {"date": "2026-08-09"}]}, fh)
    p = fh.name
check("event_count counts dated only", event_count(p) == 2)
check("event_count missing -> 0", event_count("/nope.json") == 0)
os.unlink(p)

import dupes_gate

check("geocode-only growth is the runner's",
      dupes_gate.only_runner_changes(["data/dev/venues.json", "data/prod/venues.json"]))
check("an agent edit is not runner-only",
      not dupes_gate.only_runner_changes(["data/dev/venues.json", "data/dev/sources.json"]))
check("nothing changed is not runner-only", not dupes_gate.only_runner_changes([]))
print("\nall dupes_gate tests passed")
