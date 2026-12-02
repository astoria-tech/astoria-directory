"""Deterministic backstop + gate policy for the self-healing dupe job, kept apart from
I/O so the part that must be right is pure and unit-tested. Every fn takes `run`, a
callable(list[str]) -> (rc, stdout). The AGENT edits dev only and never commits; this
module is how the RUNNER verifies dev, promotes prod, commits, or rolls the run back."""
import json
import os

TEST_TARGETS = ["test-dedupe", "test-dupescan"]

# The ONLY files the unattended agent may change (repo-relative). It reads scraped,
# untrusted event text, so whatever it was talked into doing, a run that touched
# anything else is rolled back before a single deploy or commit.
AGENT_WRITABLE = (
    "data/dev/sources.json",            # a dupe_supersedes rule
    "data/dev/dupe_review_queue.json",  # a deferred, uncertain group
    "src/scrapers/normalize.py",        # an additive keying change ...
    "tests/test_dedupe.py",             # ... plus its regression case
)
# Tracked files the RUNNER's own deploys legitimately change: every `make deploy`
# refreshes, and a refresh that pins a new venue commits the geocode-cache growth
# (refresh.commit_geocache). Those commits land after the pre-run HEAD, so
# soft_reset folds them back into the working tree alongside the agent's edits.
RUNNER_WRITABLE = ("data/dev/venues.json", "data/prod/venues.json")
# Everything the job is allowed to commit: the above plus what promote-sources
# copies into prod (data/dev/{sources,venues}.json -> data/prod/).
COMMIT_PATHS = (*AGENT_WRITABLE, *RUNNER_WRITABLE, "data/prod/sources.json")


def git_head(run):
    return run(["git", "rev-parse", "HEAD"])[1].strip()


def new_commits_since(run, head):
    out = run(["git", "rev-list", f"{head}..HEAD"])[1].strip()
    return [c for c in out.splitlines() if c]


def dirty_tree(run):
    return bool(run(["git", "status", "--porcelain"])[1].strip())


def changed_paths(run):
    """Every repo-relative path that differs from HEAD: modified, staged, deleted,
    renamed (both sides) and untracked (each file, not just its directory). Parsed
    from NUL-separated porcelain output so odd file names can't split or hide."""
    out = run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"])[1]
    entries = out.split("\0")
    paths, i = [], 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:   # rename/copy: next entry is the source
            if i < len(entries) and entries[i]:
                paths.append(entries[i])
            i += 1
    return sorted(set(paths))


def out_of_scope(paths, allowed=(*AGENT_WRITABLE, *RUNNER_WRITABLE)):
    """The changed paths a run had no business touching (empty = within scope)."""
    return sorted(p for p in paths if p not in allowed)


def only_runner_changes(paths):
    """True when every changed path is the runner's own geocode-cache growth."""
    return bool(paths) and all(p in RUNNER_WRITABLE for p in paths)


def tests_green(run):
    return all(run(["make", t])[0] == 0 for t in TEST_TARGETS)


def dupe_clusters(path):
    """How many suspected-duplicate clusters the last check-dupes audit wrote."""
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8") as fh:
        return len(json.load(fh).get("clusters", []))


def audit_clusters(run, env, report_path):
    """Re-run the residual-duplicate audit for `env`, returning its cluster count."""
    run(["make", "check-dupes", f"ENV={env}"])
    return dupe_clusters(report_path)


def no_new_dupes(before, after):
    """The audit gate: did this change introduce any NEW suspected duplicate?

    It used to demand the audit come back empty ("no suspected residual" in the
    output). That is unsatisfiable by design: check-dupes errs toward SURFACING,
    so part of what it flags is always a standing false positive — two genuinely
    different events at one venue and minute (MoMI's 6pm After Dark lantern tour
    vs. that night's 6pm screening; Socrates' ranger tree-count vs. its outdoor
    cinema). Neither can ever be "fixed", so the gate rejected every run that
    landed a real fix and rolled it back — 2026-08-30 and 2026-09-01 both threw
    away good work. Compare counts instead: a fix may clear clusters or leave the
    false positives standing, but it must never add one."""
    return after <= before


def event_count(communities_path):
    if not os.path.exists(communities_path):
        return 0
    with open(communities_path, encoding="utf-8") as fh:
        return sum(1 for e in json.load(fh).get("events", []) if e.get("date"))


def deploy(run, env):
    run(["make", "deploy", f"ENV={env}"])


def promote_sources(run):
    run(["make", "promote-sources"])


def commit_paths(run, msg, allowed=COMMIT_PATHS):
    """Commit exactly the allowed paths that changed — never `git add -A`, so a
    stray file can't ride along. Returns how many files went into the commit."""
    changed = set(changed_paths(run))
    paths = [p for p in allowed if p in changed]
    if not paths:
        return 0
    run(["git", "add", "-A", "--", *paths])
    run(["git", "commit", "-m", msg, "--", *paths])
    return len(paths)


def soft_reset(run, head):
    """Move any agent commits back into the working tree (the agent is told not to
    commit; this normalizes the case where it did, so one gate path handles both)."""
    run(["git", "reset", "--soft", head])


def hard_reset(run, head):
    run(["git", "reset", "--hard", head])
    run(["git", "clean", "-fd"])


def rollback(run, head):
    hard_reset(run, head)
    deploy(run, "dev")
    deploy(run, "prod")


def gate(tests_ok, no_new_dupes, event_drop, max_drop):
    """A change is safe to keep iff the suite is green, the audit found no NEW
    suspected duplicate (see no_new_dupes), and the event-count drop stays within
    the bound (a big drop = an over-aggressive change, not a dup fix)."""
    return tests_ok and no_new_dupes and event_drop <= max_drop
