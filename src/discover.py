#!/usr/bin/env python3
"""Phase 2 — exploratory discovery (LLM).

Asks the local `claude` CLI (headless, web tools only) to find Astoria communities
we do NOT already track, then auto-adds the new finds to data/<env>/sources.json as
`manual` sources flagged "unverified" so they appear on the site immediately. A
human (or a later refresh tweak) can assign a real fetcher and verify them.

The LLM is kept entirely out of the deterministic hot path: it only proposes new
sources here; refresh.py never calls it. Every run is logged to
data/<env>/candidates.json.

  make discover ENV=dev      # add finds to data/dev/sources.json, then deploy dev
  make discover-dry          # print finds, write nothing
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

from scrapers.jsonextract import extract_json_array
from scrapers.paths import (
    CANDIDATES,
    CODE_ROOT,
    DISCOVER_PROMPT,
    DISCOVER_RAW,
    RUN_LOG,
    SOURCES,
    SOURCES_BAK,
    ensure_data_dir,
)
from scrapers.util import claude_child_env, heal_stale_index_lock, repo_relative, resolve_claude, run_git, safe_href

ensure_data_dir()

VALID_CATEGORIES = {"forums", "chat", "meetups", "sports",
                    "neighborhood", "parks", "arts", "mutualaid", "media"}


def log(msg):
    line = f"[{datetime.datetime.now().isoformat(timespec='seconds')}] discover: {msg}"
    print(line)
    with open(RUN_LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def normalize_url(url):
    """Normalize a URL for dedupe: drop scheme/query/fragment, lowercase, strip a
    leading www. and trailing slash. Keeps the PATH so two communities on a shared
    platform (meetup.com/a vs meetup.com/b, instagram.com/x vs /y) stay distinct."""
    p = urlparse(url.strip())
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return (host + p.path.rstrip("/")).lower()


def tracked_names_and_urls(reg):
    """Names + normalized URLs already tracked, for dedupe."""
    names, urls = set(), set()
    for cat in reg["categories"]:
        for com in cat["communities"]:
            names.add(com["name"].strip().lower())
            if com.get("url"):          # curate strips `url` from a wrong-org card
                urls.add(normalize_url(com["url"]))
    return names, urls


def _host(url):
    host = urlparse((url or "").strip()).netloc.lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def denied_by(reg, url):
    """The `discovery_denylist` entry in sources.json that rejects `url`, else None.

    A deleted find leaves no card behind, so name/url dedupe can't stop discovery
    from re-proposing it — AllEvents' Astoria page was found, ruled out of scope and
    deleted on 12-09, 12-10 and 12-11, then re-added on 12-15. Each entry is
    `{host, allow_paths?, reason, denied_on}`: the host and every subdomain of it is
    denied, except paths starting with one of `allow_paths` (allevents.in's
    `/org/<slug>` organizer pages are legitimate per-community sources; only its
    city listing pages were rejected). This lives in sources.json next to the
    `"status": "closed"` tombstones, which do the same job for a single card."""
    host = _host(url)
    path = urlparse((url or "").strip()).path or "/"
    for entry in reg.get("discovery_denylist", []):
        h = (entry.get("host") or "").lower().removeprefix("www.")
        if not h or not (host == h or host.endswith("." + h)):
            continue
        if any(path.startswith(a) for a in entry.get("allow_paths", [])):
            continue
        return entry
    return None


def build_prompt(reg):
    tracked = "\n".join(
        f"- {com['name']} — {com.get('url') or '(no url)'}"
        for cat in reg["categories"] for com in cat["communities"])
    denied = "\n".join(
        f"- {d['host']}" + (f" (except {', '.join(d['allow_paths'])} pages)"
                           if d.get("allow_paths") else "")
        + (f": {d['reason']}" if d.get("reason") else "")
        for d in reg.get("discovery_denylist", []) if d.get("host"))
    with open(DISCOVER_PROMPT, encoding="utf-8") as fh:
        prompt = fh.read() + tracked + "\n"
    if denied:
        prompt += ("\nALREADY REJECTED (reviewed and deleted; do not propose anything "
                   "on these sites):\n" + denied + "\n")
    return prompt


# Discovery reads arbitrary web pages, so the model only ever gets the two web
# tools: `--tools` makes them the ONLY built-ins it has (no Bash/Edit/Write to be
# talked into using), `--allowedTools` pre-approves them for the headless run, and
# `--strict-mcp-config` drops any MCP servers. Its answer is stdout JSON that this
# script parses and writes itself, so it never needs to edit a file.
DISCOVER_TOOL_ARGS = [
    "--tools", "WebSearch", "WebFetch",
    "--allowedTools", "WebSearch", "WebFetch",
    "--strict-mcp-config",
    "--no-session-persistence",
    # Keeps ~/.claude/CLAUDE.md and the memory files out of the model's context.
    "--safe-mode",
]


def run_claude(prompt):
    claude = resolve_claude() or sys.exit("error: 'claude' CLI not found (PATH or ~/.local/bin)")
    # Empty throwaway cwd (not the repo), minimal env, prompt on stdin.
    with tempfile.TemporaryDirectory(prefix="discover-") as cwd:
        proc = subprocess.run(
            [claude, "-p", *DISCOVER_TOOL_ARGS, "--output-format", "text"],
            input=prompt, capture_output=True, text=True, timeout=1800,
            cwd=cwd, env=claude_child_env())
    if proc.returncode != 0:
        # Log BOTH streams. The 2026-09-13 weekly failure exited 1 with an empty
        # stderr four seconds in, and stdout was thrown away here — so there was
        # nothing to diagnose from and the next run (which passed) was the only
        # evidence it was transient. The CLI reports plenty of errors on stdout.
        log(f"claude failed (rc={proc.returncode}): "
            f"stderr={proc.stderr.strip()[:300] or '<empty>'} | "
            f"stdout={proc.stdout.strip()[:300] or '<empty>'}")
        sys.exit(1)
    # keep the last raw response around for debugging parse failures
    with open(DISCOVER_RAW, "w", encoding="utf-8") as fh:
        fh.write(proc.stdout)
    return proc.stdout


def parse_candidates(raw):
    """Pull the JSON array of candidates out of the model's text, tolerating code
    fences, a prose preamble, or a {"communities": [...]} wrapper. Scans for the
    first balanced [...] (or [...] inside an object) that parses to a list of
    objects, so stray brackets in prose (e.g. markdown links) don't trip it up."""
    found = extract_json_array(raw)
    if not found:
        log(f"no JSON array found in model output (saved to {DISCOVER_RAW})")
    return found


def candidate_to_source(c, today):
    """Build a sources.json community entry (manual + unverified) from a candidate."""
    netloc = urlparse(c["url"]).netloc
    entry = {
        "name": c["name"].strip(),
        "url": c["url"].strip(),
        "platform": c.get("platform", "web"),
        "description": (c.get("description") or "").strip(),
        "tags": c.get("tags", []),
        "unverified": True,
        "discovery": {"found_via": c.get("found_via", "discover.py"), "found_on": today},
        "last_activity": {
            "date": None,
            "summary": "Discovered automatically; not yet verified",
            "where": netloc, "source_url": c["url"], "confidence": "unknown",
        },
        "fetch": {"type": "manual", "reason": f"discovered {today}; unverified"},
    }
    if c.get("members"):
        entry["members"] = c["members"]
    return entry


def _git(*args):
    """Run git from CODE_ROOT (src/, inside the checkout). Returns (rc, output)."""
    return run_git(CODE_ROOT, *args)


def commit_finds():
    """Commit the sources/candidates this run just wrote.

    Same hazard `commit_geocache` exists for in refresh.py, and it bit us the same
    way: discovery writes the *tracked* data/<env>/{sources,candidates}.json, while
    the 05:00 dupe self-heal job refuses to start on a dirty tree (its rollback is
    `git reset --hard`, so running dirty would eat uncommitted work). The two timers
    collide by design — discovery runs Sunday 04:00, the dupes job daily at 05:00 —
    so EVERY Sunday's dupes run aborted with "working tree dirty at start; nothing
    run" until a human committed by hand. Observed 2026-08-16. The writer cleans up
    after itself.

    Scoped via `git commit -- <paths>`, so unrelated dirty or staged work is never
    swept in. Never pushes, and never fails the run — a git problem here is worth a
    log line, not a lost discovery. Set ASTORIA_NO_AUTOCOMMIT=1 to opt out.
    """
    if os.environ.get("ASTORIA_NO_AUTOCOMMIT"):
        return
    paths = [p for p in (SOURCES, CANDIDATES)
             if _git("ls-files", "--error-unmatch", "--", p)[0] == 0]
    if not paths:
        return                                       # not tracked (e.g. a dist copy)
    rc, dirty = _git("status", "--porcelain", "--", *paths)
    if rc != 0 or not dirty.strip():
        return                                       # unchanged — nothing to commit
    rels = [repo_relative(CODE_ROOT, p) for p in paths]
    heal_stale_index_lock(CODE_ROOT, log)
    rc, out = _git("commit", "-q", "-m",
                   "chore(data): discovery finds (" + ", ".join(rels) + ")",
                   "--", *paths)
    if rc != 0:
        log(f"  discovery: could not commit {', '.join(rels)}: {out.strip()[:200]}")
    else:
        log(f"  discovery: committed {', '.join(rels)}")


def main():
    dry = "--dry-run" in sys.argv
    from_raw = "--from-raw" in sys.argv  # reuse the last saved response, skip claude
    with open(SOURCES, encoding="utf-8") as fh:
        reg = json.load(fh)
    names, urls = tracked_names_and_urls(reg)
    cats_by_id = {cat["id"]: cat for cat in reg["categories"]}

    log("starting discovery run" + (" (--from-raw)" if from_raw else ""))
    if from_raw:
        with open(DISCOVER_RAW, encoding="utf-8") as fh:
            raw = fh.read()
    else:
        raw = run_claude(build_prompt(reg))
    candidates = parse_candidates(raw)
    log(f"model returned {len(candidates)} candidate(s)")

    added, skipped = [], []
    today = datetime.date.today().isoformat()
    for c in candidates:
        if not isinstance(c, dict) or not c.get("name") or not c.get("url"):
            continue
        # The model read untrusted web pages: a community link must be plain http(s).
        url = safe_href(c["url"]) if isinstance(c["url"], str) else ""
        if not url.startswith(("http://", "https://")):
            skipped.append(f"{c['name']} (unsafe url {c['url']!r})")
            continue
        c = {**c, "url": url}
        name_k = c["name"].strip().lower()
        url_k = normalize_url(c["url"])
        cat_id = c.get("category")
        if name_k in names or url_k in urls:
            skipped.append(f"{c['name']} (already tracked)")
            continue
        if denied_by(reg, c["url"]):
            skipped.append(f"{c['name']} (denied host {_host(c['url'])}: previously deleted)")
            continue
        if cat_id not in VALID_CATEGORIES:
            skipped.append(f"{c['name']} (bad category {cat_id!r})")
            continue
        cats_by_id[cat_id]["communities"].append(candidate_to_source(c, today))
        names.add(name_k)
        urls.add(url_k)
        added.append(f"{c['name']} -> {cat_id}")

    for line in added:
        log(f"  + {line}")
    for line in skipped:
        log(f"  - skip {line}")

    record = {
        "ran_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "returned": len(candidates), "added": added, "skipped": skipped,
    }
    if dry:
        log(f"dry-run — would add {len(added)}, skip {len(skipped)} (nothing written)")
        print(json.dumps(candidates, indent=2, ensure_ascii=False))
        return 0

    # append to the candidates history log
    history = []
    if os.path.exists(CANDIDATES):
        try:
            with open(CANDIDATES, encoding="utf-8") as fh:
                history = json.load(fh)
        except (ValueError, OSError):
            history = []
    history.append(record)
    with open(CANDIDATES, "w", encoding="utf-8") as fh:
        json.dump(history, fh, indent=2, ensure_ascii=False)

    if added:
        ensure_data_dir()                       # SOURCES_BAK lives under DATA (the dist)
        tmp = SOURCES + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:      # closed (flushed) before the swap
            json.dump(reg, fh, indent=2, ensure_ascii=False)
        os.replace(SOURCES, SOURCES_BAK)
        os.replace(tmp, SOURCES)

    log(f"discovery done — added {len(added)}, skipped {len(skipped)}. "
        f"Run refresh.py to publish.")
    commit_finds()
    return 0


if __name__ == "__main__":
    sys.exit(main())
