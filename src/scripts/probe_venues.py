#!/usr/bin/env python3
"""Venue calendar probe — classify how (if at all) a venue's site exposes events.

Give it a JSON list of venues ({name, url, events_url?}) and it fetches each,
detects the site platform, tests for every machine-readable calendar signal we
know how to consume, and recommends a fetcher type (or flags it as needing a
custom parser / being JS-only). Reusable: re-run as you find more venues.

  .venv/bin/python scripts/probe_venues.py venues.json
  .venv/bin/python scripts/probe_venues.py --urls https://a.com https://b.com

Writes the full classification to data/venue_probe.json.
"""
import json
import os
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bs4 import BeautifulSoup

from scrapers import framer, jsonld
from scrapers.http import Http
from scrapers.paths import VENUE_PROBE, ensure_data_dir

# A real iCal link: a .ics file, an `ical=` query param, or /ical as a path
# segment. Deliberately NOT a bare "ical" substring — that matched
# href="/historical-club-stats" and sent a curate pass chasing a feed that
# didn't exist (2026-08-16).
_ICAL_HREF_RE = re.compile(r"\.ics(?:[?#]|$)|[?&]ical=|/ical(?:[/?#]|$)")

PLATFORMS = [
    ("squarespace", ("squarespace", "static1.squarespace")),
    ("wix", ("wixstatic", "wix.com", "_wix")),
    ("shopify", ("cdn.shopify", "shopify")),
    ("framer", ("__framer", "framerusercontent")),
    ("webflow", ("webflow", "wf-")),
    ("wordpress+tribe", ("tribe-events", "tribe_events")),
    ("wordpress", ("wp-content", "wp-json")),
]


def detect_platform(html):
    low = html.lower()
    for name, needles in PLATFORMS:
        if any(n in low for n in needles):
            return name
    return "custom/unknown"


def _probe_url(http, url, kind):
    """Return (ok, detail). kind controls how we validate the response."""
    try:
        text = http.get_text(url)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}"
    if kind == "ical":
        return ("BEGIN:VCALENDAR" in text), ("ics" if "BEGIN:VCALENDAR" in text else "not-ics")
    if kind == "sqsp":
        try:
            d = json.loads(text)
            n = len(d.get("upcoming", []))
            return (("upcoming" in d) and n > 0), f"upcoming={len(d.get('upcoming',[]))}"
        except ValueError:
            return False, "not-json"
    if kind == "tribe":
        try:
            d = json.loads(text)
            return (len(d.get("events", [])) > 0), f"events={len(d.get('events',[]))}"
        except ValueError:
            return False, "not-json"
    return False, "?"


def probe(http, venue):
    url = venue["url"]
    page = venue.get("events_url") or url
    result = {"name": venue.get("name"), "url": url, "events_url": venue.get("events_url"),
              "platform": None, "signals": {}, "recommend": "manual"}
    try:
        html = http.get_text(page)
    except Exception as exc:  # noqa: BLE001
        result["recommend"] = f"unreachable ({type(exc).__name__})"
        return result

    platform = detect_platform(html)
    result["platform"] = platform
    soup = BeautifulSoup(html, "lxml")
    signals = result["signals"]

    # 1) schema.org Event JSON-LD
    src = {"name": venue.get("name"), "url": page, "_community": venue.get("name"),
           "_category": "arts", "fetch": {"url": page}}
    signals["jsonld_events"] = len(jsonld.harvest(html, src))

    # 2) iCal link present on the page, or common endpoints.
    # Match a real iCal signal — a .ics file, an `ical=` query param, or /ical as a
    # path segment — NOT a bare "ical" substring. That used to match
    # href="/historical-club-stats", which sent a curate pass chasing a nonexistent
    # feed on Sporting Astoria's site (2026-08-16).
    ical_hrefs = [a["href"] for a in soup.find_all("a", href=True)
                  if _ICAL_HREF_RE.search(a["href"].lower())]
    signals["ical_link"] = bool(ical_hrefs)

    # 3) RSS/Atom feed link
    feeds = [link.get("href") for link in soup.find_all("link")
             if "rss" in (link.get("type") or "").lower() or "atom" in (link.get("type") or "").lower()]
    signals["rss"] = bool(feeds)

    # 4) platform-specific probes
    if platform == "squarespace":
        _, detail = _probe_url(http, page.rstrip("/") + ("&" if "?" in page else "?") + "format=json", "sqsp")
        signals["squarespace_events"] = detail
    if platform in ("wordpress", "wordpress+tribe"):
        base = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
        _, detail = _probe_url(http, base + "/wp-json/tribe/events/v1/events?per_page=5", "tribe")
        signals["tribe_rest"] = detail
        _, ical_detail = _probe_url(http, page.rstrip("/") + "/?ical=1", "ical")
        signals["tribe_ical"] = ical_detail
    if platform == "framer":
        signals["framer_date_blocks"] = sum(
            1 for el in soup.find_all(["div", "p", "span", "li"])
            if framer.EVENT_RE.match(" ".join(el.get_text(" ", strip=True).split())))

    # ---- recommendation ----
    if signals["jsonld_events"] > 0:
        result["recommend"] = "jsonld"
    elif signals.get("squarespace_events", "").startswith("upcoming=") and signals["squarespace_events"] != "upcoming=0":
        result["recommend"] = "squarespace"
    elif signals.get("tribe_ical") == "ics" or (signals.get("tribe_rest", "").startswith("events=") and signals["tribe_rest"] != "events=0"):
        result["recommend"] = "ical (tribe ?ical=1)"
    elif signals.get("framer_date_blocks", 0) > 0:
        result["recommend"] = "framer"
    elif signals.get("ical_link"):
        result["recommend"] = "ical (verify: may be per-event)"
    elif signals["rss"]:
        result["recommend"] = "rss (freshness only)"
    elif platform in ("wix", "shopify"):
        result["recommend"] = f"custom parser needed ({platform}) / likely JS-only"
    else:
        result["recommend"] = "manual / no machine-readable calendar"
    return result


def main():
    args = sys.argv[1:]
    if args and args[0] == "--urls":
        venues = [{"name": u, "url": u} for u in args[1:]]
    elif args:
        venues = json.load(open(args[0], encoding="utf-8"))
    else:
        sys.exit("usage: probe_venues.py <venues.json> | --urls <url>...")

    http = Http(cache_ttl=3600)
    results = []
    print(f"{'VENUE':30} {'PLATFORM':16} {'RECOMMEND':28} SIGNALS")
    print("-" * 110)
    for v in venues:
        r = probe(http, v)
        results.append(r)
        sigs = " ".join(f"{k}={v}" for k, v in r["signals"].items() if v and v not in (0, "0"))
        print(f"{(r['name'] or '')[:30]:30} {(r['platform'] or '')[:16]:16} {r['recommend'][:28]:28} {sigs[:46]}")

    ensure_data_dir()
    json.dump(results, open(VENUE_PROBE, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    rec = {}
    for r in results:
        rec[r["recommend"].split(" ")[0]] = rec.get(r["recommend"].split(" ")[0], 0) + 1
    print("\nsummary:", dict(sorted(rec.items(), key=lambda x: -x[1])))
    print(f"wrote {VENUE_PROBE}")


if __name__ == "__main__":
    main()
