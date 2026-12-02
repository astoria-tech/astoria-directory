"""Reddit fetcher: read a subreddit's newest posts via its public .rss feed for a
last_activity signal (subreddits aren't event-structured).

Reddit's anonymous per-IP budget is tiny (~1 request per ~30s window), so we're
rate-limit aware: we read `x-ratelimit-remaining`/`x-ratelimit-reset` from each
response and record when the window resets on the shared Http client. A call we
know would be throttled is SKIPPED (a note, not an error) instead of firing a 429,
so the first subreddit each run gets fresh data and the rest ride on curated data
until the window reopens."""
import time

import feedparser

from .normalize import FetchResult, parse_date


def fetch(source, http):
    sub = source["fetch"]["sub"]
    url = f"https://www.reddit.com/r/{sub}/new/.rss"

    # Only ~1 token per rate-limit window, so refresh.py picks one subreddit per run
    # (rotating); the others yield so the chosen one reliably gets the token.
    chosen = getattr(http, "reddit_chosen_sub", None)
    if chosen and sub != chosen:
        return FetchResult(note=f"yielding Reddit token to r/{chosen} this run")

    now = time.time()
    if now < getattr(http, "reddit_blocked_until", 0):
        wait = int(http.reddit_blocked_until - now)
        return FetchResult(note=f"skipped — Reddit rate-limit window open in ~{wait}s")

    resp = http.get_response(url, accept="application/atom+xml, application/rss+xml, */*")
    reset = float(resp.headers.get("x-ratelimit-reset", 0) or 0)
    remaining = float(resp.headers.get("x-ratelimit-remaining", 1) or 1)

    if resp.status_code == 429:
        http.reddit_blocked_until = time.time() + (reset or 60)
        return FetchResult(note=f"Reddit 429 — backing off ~{int(reset or 60)}s")
    if resp.status_code != 200:
        return FetchResult(note=f"Reddit HTTP {resp.status_code}")
    # this request likely used the last token in the window — make the next reddit
    # source this run skip rather than 429
    if remaining <= 0 and reset:
        http.reddit_blocked_until = time.time() + reset

    feed = feedparser.parse(resp.text)
    if not feed.entries:
        return FetchResult(note="no posts returned")
    entry = feed.entries[0]
    when = entry.get("updated") or entry.get("published")
    return FetchResult(last_activity={
        "date": parse_date(when),
        "summary": "Latest post: " + (entry.get("title") or "").strip()[:120],
        "where": "reddit.com",
        "source_url": entry.get("link") or f"https://www.reddit.com/r/{sub}/new/",
        "confidence": "high",
    })
