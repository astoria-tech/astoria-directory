"""Small stdlib-only helpers shared across the pipeline.

Lives in `scrapers/` because a built dist ships only `scrapers/`, `pagegen/`,
`refresh.py` and `serve.py`: anything refresh.py or pagegen needs at runtime has
to sit in one of those two packages. The `src/` top-level tools (discover,
dupes_scan, dupes_job) import it from here too. serve.py deliberately imports
nothing from the project and does not use this module.
"""
import os
import re
import shutil
import subprocess
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

# The calendar's one timezone: every event is local to Astoria, Queens.
EASTERN = ZoneInfo("America/New_York")

_SAFE_SCHEMES = ("http", "https", "mailto")

# C0 control characters XML 1.0 forbids (tab, LF and CR are allowed).
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def safe_href(url):
    """Return `url` if it is safe to use as a link, else "".

    Event URLs are scraped from third-party sites, so a `javascript:` or `data:`
    URL must never reach an <a href> (stored XSS served from our own domain) or a
    feed. Allows http/https/mailto, a protocol-relative `//host/...` (upgraded to
    https), and a site-relative `/path`. A path starting with a backslash (`/\\host`,
    `\\host`) is NOT treated as relative: browsers read it as `//host`. Anything
    else, including an empty or missing url, returns ""."""
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/") and not url.startswith("/\\"):
        return url
    if urlsplit(url).scheme.lower() in _SAFE_SCHEMES:
        return url
    return ""


def strip_xml_invalid(text):
    """Drop the control characters XML 1.0 forbids, so a hostile or garbled title
    can't make a feed unparseable."""
    return _XML_INVALID.sub("", text or "")


def run_git(cwd, *args):
    """Run git in `cwd`. Returns (rc, output); rc is non-zero if git is missing."""
    try:
        p = subprocess.run(("git", *args), cwd=cwd, capture_output=True,
                           text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


# A git index.lock older than this, with no git process in the repo, is a leftover
# from a git that died (2026-10-16: a zero-byte one blocked every timer auto-commit
# for six days). Real git operations here hold the lock for well under a second.
STALE_LOCK_SECS = 600


def stale_lock_action(exists, age_secs, git_running, threshold=STALE_LOCK_SECS):
    """Pure decision for heal_stale_index_lock: 'none' (no lock), 'remove' (old and
    nothing is using it), or 'keep' (fresh, or a git process may own it)."""
    if not exists:
        return "none"
    if git_running or age_secs is None or age_secs < threshold:
        return "keep"
    return "remove"


def _git_running_in(top):
    """True if any git process has its cwd inside the checkout `top`. Reads /proc.
    A git process whose cwd we cannot read (another user's) counts as running, so
    the answer only errs toward keeping the lock."""
    top = os.path.realpath(top)
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return True                              # can't look: assume busy
    for pid in pids:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                argv0 = fh.read().split(b"\0", 1)[0].decode("utf-8", "replace")
        except OSError:
            continue                             # exited, or not ours to read
        name = os.path.basename(argv0)
        if name != "git" and not name.startswith("git-"):
            continue
        try:
            cwd = os.path.realpath(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            return True
        if cwd == top or cwd.startswith(top + os.sep):
            return True
    return False


def heal_stale_index_lock(cwd, log, now=None, git_running=None):
    """Remove the checkout's .git/index.lock if it is stale, before an auto-commit.

    Stale means older than STALE_LOCK_SECS with no git process running in this
    repo. Anything else is left alone, and the caller's commit then fails and logs
    the way it always has. Returns the action taken ('none' | 'keep' | 'remove').
    `now` and `git_running` are injectable for tests."""
    import time
    rc, gd = run_git(cwd, "rev-parse", "--absolute-git-dir")
    if rc != 0 or not gd.strip():
        return "none"
    lock = os.path.join(gd.strip(), "index.lock")
    try:
        age = (now if now is not None else time.time()) - os.stat(lock).st_mtime
    except OSError:
        return "none"
    if git_running is None:
        rc, top = run_git(cwd, "rev-parse", "--show-toplevel")
        git_running = _git_running_in(top.strip() if rc == 0 and top.strip() else cwd)
    action = stale_lock_action(True, age, git_running)
    if action == "remove":
        try:
            os.remove(lock)
        except OSError as e:
            log(f"  STALE GIT LOCK: could not remove {lock} ({int(age)}s old): {e}")
            return "keep"
        log(f"  STALE GIT LOCK REMOVED: {lock} was {int(age)}s old with no git "
            f"process running in the repo; a git command died holding it")
    else:
        log(f"  git lock present: {lock} ({int(age)}s old"
            f"{', git running' if git_running else ''}); leaving it")
    return action


def repo_relative(cwd, path):
    """`path` relative to the git checkout containing `cwd` (data/dev/venues.json),
    for messages; falls back to relative-to-`cwd` outside a checkout."""
    rc, top = run_git(cwd, "rev-parse", "--show-toplevel")
    root = top.strip() if rc == 0 and top.strip() else cwd
    return os.path.relpath(os.path.realpath(path), os.path.realpath(root))


CLAUDE_FALLBACK = os.path.expanduser("~/.local/bin/claude")


def claude_child_env():
    """Smallest environment a headless claude call needs: no scraper secrets."""
    env = {"HOME": os.environ.get("HOME", os.path.expanduser("~")),
           "PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "TERM": "dumb"}
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        env["CLAUDE_CONFIG_DIR"] = os.environ["CLAUDE_CONFIG_DIR"]
    # Token-usage telemetry for an ops dashboard, when a unit drop-in
    # sets these; they carry no secrets, only where to send per-request token counts.
    for k, v in os.environ.items():
        if k.startswith("OTEL_") or k == "CLAUDE_CODE_ENABLE_TELEMETRY":
            env[k] = v
    return env


def resolve_claude():
    """Path to the `claude` CLI: PATH first, then ~/.local/bin (systemd units run
    with a minimal PATH). None if neither exists; callers decide whether that is
    fatal."""
    path = shutil.which("claude")
    if path:
        return path
    return CLAUDE_FALLBACK if os.path.exists(CLAUDE_FALLBACK) else None
