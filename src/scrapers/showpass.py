"""Showpass venue fetcher. Some venues sell through Showpass and publish nothing
machine-readable on their own site (the Chocolate Factory Theater's /events page is
JS with no JSON-LD), but Showpass's public API lists a venue's upcoming events:
`https://www.showpass.com/api/public/events/?venue=<id>`, paged via `next`.
`starts_on` is UTC ("2026-10-15T23:00:00Z"); parse_date/parse_time convert a
tz-aware string to Eastern, so a 7 PM show lands on the right date.

Config: {"type": "showpass", "venue": 10160}
"""
import json

from .normalize import FetchResult, make_event, parse_time

API = "https://www.showpass.com/api/public/events/?venue={venue}"
MAX_PAGES = 5


def events_from_results(source, results):
    events = []
    for it in results:
        start = it.get("starts_on")
        url = it.get("frontend_details_url")
        ev = make_event(source, title=it.get("name") or "", date_=start,
                        time=parse_time(start), end=parse_time(it.get("ends_on")),
                        url=url, source_url=url, confidence="high")
        if ev:
            events.append(ev)
    return events


def fetch(source, http):
    url = API.format(venue=source["fetch"]["venue"])
    results = []
    for _ in range(MAX_PAGES):
        data = json.loads(http.get_text(url, accept="application/json"))
        results.extend(data.get("results") or [])
        url = data.get("next")
        if not url:
            break
    events = events_from_results(source, results)
    if not events:
        return FetchResult(note=f"Showpass venue has no upcoming events ({len(results)} results)")
    soonest = min(events, key=lambda e: (e["date"], e.get("time") or ""))
    return FetchResult(events=events, last_activity={
        "date": soonest["date"], "summary": "Upcoming: " + soonest["title"][:120],
        "where": "showpass.com", "source_url": soonest["url"], "confidence": "high"})
