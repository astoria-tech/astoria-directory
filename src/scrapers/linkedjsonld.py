"""Linked-JSON-LD fetcher (static list → detail JSON-LD). For sites whose event
list is plain server-rendered HTML with per-event detail pages that each carry a
schema.org `Event` JSON-LD — e.g. Grove 34's Webflow site: the homepage links
every current show as `/shows/<slug>`, and each show page has a full Event blob
(name, tz-aware startDate, street address) but no feed and no list-page JSON-LD.

wixevents minus the headless render: fetch the list page (cheap cached HTTP),
collect links matching `link_pattern`, fetch each detail page, harvest via the
shared `jsonld.harvest`. The harvested Event rarely carries its own `url`, so
both `url` and `source_url` are stamped with the detail page — the event's own
authoritative page, exactly what we want the calendar to link to (never the
site root, never an aggregator).

Config: {"type": "linkedjsonld", "url": "<list url>", "link_pattern": "/shows/"}
`link_pattern` is a substring match against each anchor's path.
"""
from bs4 import BeautifulSoup

from . import jsonld
from .normalize import FetchResult
from .rendered import absolutize_url


def fetch(source, http):
    cfg = source["fetch"]
    list_url = cfg["url"]
    pattern = cfg["link_pattern"]
    soup = BeautifulSoup(http.get_text(list_url), "lxml")

    seen, urls = set(), []
    for a in soup.select("a[href]"):
        href = absolutize_url(list_url, (a.get("href") or "").split("?")[0])
        if pattern in href and href not in seen:
            seen.add(href)
            urls.append(href)
    if not urls:
        return FetchResult(note=f"no '{pattern}' links on the list page "
                           "(site layout may have changed)")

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
            # the detail page IS the event's own page — link there, not the
            # JSON-LD's usual fallback (the community home page)
            ev["url"] = url
            ev["source_url"] = url
            events.append(ev)

    if not events:
        return FetchResult(note=f"{len(urls)} '{pattern}' pages but no "
                           "schema.org Event JSON-LD parsed")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events",
        "where": list_url.split("/")[2],
        "source_url": list_url,
        "confidence": "high",
    })
