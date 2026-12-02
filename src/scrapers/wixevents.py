"""Wix Events fetcher (list → detail JSON-LD). A Wix Events widget page
(e.g. Raising Astoria's /event-list) is JS-rendered with no feed and no JSON-LD on
the list itself — but each event's `/event-details/<slug>` page carries a clean
schema.org `Event` JSON-LD (name, `startDate` with tz, `location`). So: render the
list to collect the detail-page URLs, then fetch each detail page (cheap cached
HTML, no render) and harvest its Event via the shared `jsonld.harvest`. Mirrors the
socrates list→detail pattern.

Config: `{"type": "wixevents", "url": "<event-list url>", "exclude_titles"?: [...]}`
(`exclude_titles`: case-insensitive title substrings to drop, as in the other
fetchers; e.g. a cafe's "Closed for Private Event" calendar blocks). Events are
attributed to this source's community (a group like Raising Astoria hosts its own
events at various venues), with the JSON-LD venue kept as the map `location`. `source_url` points at
each event's own detail page for provenance.
"""
import json
import re

from bs4 import BeautifulSoup

from . import jsonld
from .normalize import FetchResult, make_event, parse_time

_DETAIL = re.compile(r"/event-details/")


def _warmup_events(soup, source, list_url):
    """Events from the widget's embedded `wix-warmup-data` JSON.

    An event whose registration is EXTERNAL (Luma, Eventbrite) has no
    `/event-details/` page at all — the list's title and "Buy Tickets" both link
    straight off-site. Raising Astoria's whole October list was one such event, so
    the detail-page path found nothing and the source read as broken. The widget
    still embeds every listed event's title, UTC start/end, venue and registration
    link in its warmup JSON, so read them from there."""
    tag = soup.find("script", id="wix-warmup-data")
    if not tag:
        return []
    try:
        blob = json.loads(tag.string or tag.get_text() or "")
    except (ValueError, TypeError):
        return []
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "scheduling" in node and "title" in node and "slug" in node:
                found.append(node)
                return
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(blob)
    site = "/".join(list_url.split("/")[:3])
    events = []
    for obj in found:
        cfg = (obj.get("scheduling") or {}).get("config") or {}
        start = cfg.get("startDate")
        if cfg.get("scheduleTbd") or not start:
            continue
        reg = obj.get("registration") or {}
        url = (reg.get("external") or {}).get("registration") \
            or f"{site}/event-details/{obj['slug']}"
        loc = obj.get("location") or {}
        location = ", ".join(filter(None, [loc.get("name"), loc.get("address")])) or None
        ev = make_event(source, title=obj.get("title"), date_=start,
                        time=parse_time(start),
                        end=parse_time(cfg.get("endDate")) if not cfg.get("endDateHidden") else None,
                        url=url, location=location, source_url=list_url,
                        confidence="high")
        if ev:
            events.append(ev)
    return events


def fetch(source, http):
    from .headless import render_html
    list_url = source["fetch"]["url"]
    html = render_html(list_url)
    soup = BeautifulSoup(html, "lxml")

    # Collect the detail-page URLs the list links to (dedup, drop query strings).
    seen, urls = set(), []
    for a in soup.select("a[href]"):
        href = (a.get("href") or "").split("?")[0]
        if _DETAIL.search(href) and href not in seen:
            seen.add(href)
            urls.append(href)
    events, seen_ev = [], set()
    for url in urls:
        try:
            detail = http.get_text(url)
        except Exception:  # noqa: BLE001 — one dead detail page shouldn't sink the run
            continue
        for ev in jsonld.harvest(detail, source):
            key = (ev.get("date"), (ev.get("title") or "").lower())
            if key in seen_ev:
                continue
            seen_ev.add(key)
            ev["source_url"] = url  # provenance = the event's own page, not the list
            # ...and it's the event's AUTHORITATIVE page too, which is what the app
            # links to. Wix's JSON-LD usually omits `url`, so make_event fell back to
            # the source's site ROOT: The Rabbit Hole's three watch parties all
            # pointed at therabbithole.nyc, a homepage with no event on it (exactly
            # check-links' "bare-domain" smell). Only fill when the JSON-LD gave us
            # nothing better than that root, so a real canonical url still wins.
            root = (source.get("url") or "").rstrip("/")
            if not ev.get("url") or ev["url"].rstrip("/") == root:
                ev["url"] = url
            events.append(ev)

    # Externally-registered events never get a detail page; pick them up (and any
    # detail page that failed to fetch) from the embedded widget data.
    for ev in _warmup_events(soup, source, list_url):
        key = (ev.get("date"), (ev.get("title") or "").lower())
        if key not in seen_ev:
            seen_ev.add(key)
            events.append(ev)

    exclude = [t.lower() for t in (source["fetch"].get("exclude_titles") or ())]
    kept = [e for e in events
            if not any(t in (e.get("title") or "").lower() for t in exclude)]
    excluded, events = len(events) - len(kept), kept
    note = f"exclude_titles dropped {excluded} listing(s)" if excluded else None

    if not events:
        if note:
            return FetchResult(note=note)
        if not urls:
            return FetchResult(note="no /event-details/ links or embedded events on "
                               "the Wix list (widget layout may have changed, or "
                               "nothing is scheduled)")
        return FetchResult(note=f"{len(urls)} event-details pages but no "
                           "schema.org Event JSON-LD parsed")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events",
        "where": list_url.split("/")[2],
        "source_url": list_url,
        "confidence": "high",
    }, note=note)
