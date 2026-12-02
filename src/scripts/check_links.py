#!/usr/bin/env python3
"""Upcoming-week link check: does each next-7-days event actually link to a page
that SHOWS that event? (curate health pass, tier 1 — cheap, deterministic.)

The DiWine/Quays failure mode — an event whose link points at a venue's home page,
a dead aggregator, or the wrong occurrence — is invisible to the refresh pipeline:
the event parses fine, it just links nowhere useful. This check fetches each
upcoming-week event's URL (static HTTP, cached) and classifies how well the page
corroborates the event:

  ok           — the page's text contains the event's distinctive title tokens
  date-only    — title tokens absent but the event's date is on the page
  bare-domain  — the link is a bare site root (a home-page link, the DiWine smell)
  unconfirmed  — reachable, but neither title nor date found in the STATIC HTML
                 (often a JS-rendered calendar — needs a real look)
  dead         — HTTP/network error (404, DNS, timeout)

It is deliberately tier 1: `ok` is auto-confirmed, but `bare-domain`, `unconfirmed`,
and `dead` are exactly the links a human/agent should open (WebFetch/render) and
verify by eye during curate, then fix the source (repoint the URL, drop it, or wire
a per-event fetcher) — the generalization of the DiWine and Quays fixes.

Run:  make check-links ENV=dev        (reads the deployed dist's communities.json)
"""
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scrapers.http import Http
from scrapers.normalize import significant_tokens
from scrapers.paths import COMMUNITIES, LINK_REPORT, ensure_data_dir

WINDOW_DAYS = 7
# Login-walled hosts whose event pages never render in static HTML — flagged as
# `social` (open-to-verify) rather than pretending we could confirm them statically.
SOCIAL = ("instagram.com", "facebook.com", "fb.com", "fb.me")
# Statuses that mean "the page is there but declined US" (anti-bot / rate limit /
# transient) — not a broken link. Reported as `blocked`, lower priority than `dead`.
BLOCKED_STATUS = {401, 403, 405, 429, 500, 502, 503, 504}
HOST_GAP = 0.5  # min seconds between hits to the same host (be a polite neighbor)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _visible_text(html):
    # drop script/style bodies, then tags, then collapse whitespace — a rough but
    # cheap approximation of what a reader would see.
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    return _WS.sub(" ", _TAG.sub(" ", html)).lower()


def _date_variants(iso):
    try:
        d = datetime.strptime(iso, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return []
    return {
        iso,
        d.strftime("%B %-d").lower(),      # july 30
        d.strftime("%b %-d").lower(),      # jul 30
        d.strftime("%-m/%-d"),             # 7/30
    }


def classify(event, http):
    url = event.get("url")
    title = event.get("title") or ""
    if not url:
        return {"verdict": "dead", "detail": "no url"}

    host = urlparse(url).netloc.lower()
    bare = urlparse(url).path.strip("/") == ""

    try:
        text = _visible_text(http.get_text(url, attempts=1))
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else None
        if code in BLOCKED_STATUS:
            return {"verdict": "blocked", "detail": f"HTTP {code} (bot-walled/rate-limited "
                    "— open in a browser to confirm)"}
        return {"verdict": "dead", "detail": f"HTTP {code}"}
    except requests.Timeout:
        return {"verdict": "blocked", "detail": "timed out (slow host — open in a browser)"}
    except requests.RequestException as exc:  # DNS, connection refused, bad URL…
        return {"verdict": "dead", "detail": type(exc).__name__}

    tokens = significant_tokens(title)
    found = {t for t in tokens if t in text}
    have_title = tokens and len(found) >= max(1, (len(tokens) + 1) // 2)
    have_date = any(v in text for v in _date_variants(event.get("date")))

    if have_title:
        return {"verdict": "ok", "detail": f"title tokens on page ({', '.join(sorted(found))})"}
    if bare:
        return {"verdict": "bare-domain", "detail": "links to a site root, not an event page"}
    if have_date:
        return {"verdict": "date-only", "detail": "date on page but title tokens absent"}
    if any(host.endswith(s) for s in SOCIAL):
        return {"verdict": "social", "detail": "login-walled (Instagram/Facebook) — open to verify"}
    return {"verdict": "unconfirmed",
            "detail": "neither title nor date in static HTML (may be JS-rendered)"}


# most- to least-actionable; the first three get the hand-verify callout
ORDER = ["dead", "bare-domain", "unconfirmed", "blocked", "social", "date-only", "ok"]
VERIFY = ("dead", "bare-domain", "unconfirmed")


def main():
    if not os.path.exists(COMMUNITIES):
        sys.exit(f"no communities.json at {COMMUNITIES} — run `make deploy ENV=<env>` first")
    events = json.load(open(COMMUNITIES))["events"]
    today = date.today()
    end = today + timedelta(days=WINDOW_DAYS)
    upcoming = sorted(
        (e for e in events if e.get("date")
         and today <= datetime.strptime(e["date"], "%Y-%m-%d").date() <= end),
        key=lambda e: (e["date"], e.get("time") or ""))

    http = Http(timeout=8)
    rows = []
    last_hit = {}
    for e in upcoming:
        host = urlparse(e.get("url") or "").netloc.lower()
        wait = HOST_GAP - (time.monotonic() - last_hit.get(host, 0)) if host else 0
        if wait > 0:
            time.sleep(wait)
        r = classify(e, http)
        if host:
            last_hit[host] = time.monotonic()
        rows.append({"date": e["date"], "time": e.get("time"), "title": e.get("title"),
                     "community": e.get("community"), "url": e.get("url"), **r})

    counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in ORDER}
    print(f"checked {len(rows)} events in the next {WINDOW_DAYS} days: "
          + ", ".join(f"{counts[v]} {v}" for v in ORDER if counts[v]))

    # Dedupe the verify-list by URL — an aggregator points many events at one post,
    # and one broken source URL recurs across a weekly series; show each link once.
    flagged = [r for r in rows if r["verdict"] in VERIFY]
    by_url = {}
    for r in flagged:
        by_url.setdefault(r["url"], []).append(r)
    if by_url:
        print(f"\n{len(by_url)} distinct link(s) to VERIFY by hand — open each, confirm it "
              "shows the event, then fix the source (repoint / drop / wire a fetcher):\n")
        for url, group in sorted(by_url.items(),
                                 key=lambda kv: (ORDER.index(kv[1][0]["verdict"]), kv[1][0]["date"])):
            g = group[0]
            extra = f"  (+{len(group) - 1} more event{'s' if len(group) > 2 else ''})" if len(group) > 1 else ""
            print(f"  [{g['verdict']:11s}] {g['date']}  {g['title'][:52]}{extra}")
            print(f"       {g['community']}  →  {url}")
            print(f"       {g['detail']}")
        print()
    else:
        print("no broken or unverifiable upcoming-week links ✓")
    if counts["blocked"] or counts["social"]:
        print(f"(also {counts['blocked']} blocked + {counts['social']} social links — "
              "bot-walled/login-walled, spot-check in a browser; see the report)")

    ensure_data_dir()
    json.dump({"window_days": WINDOW_DAYS, "checked": len(rows), "counts": counts,
               "events": rows}, open(LINK_REPORT, "w"), indent=2)
    print(f"wrote {LINK_REPORT}")


if __name__ == "__main__":
    main()
