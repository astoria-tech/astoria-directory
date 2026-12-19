"""Event Calendar App fetcher (eventcalendarapp.com, a Shopify/Wix/Squarespace
calendar widget). The widget on the venue's page is an empty
`<div class="eca-app-container" data-widgetuuid="…">` plus `window.eventCalId=…`;
the browser then reads a public JSON API, which we read directly:

    https://api.eventcalendarapp.com/events?id=<calendar id>&widgetUuid=<uuid>

Each event carries `timezoneStart`/`timezoneEnd` (venue-local ISO, no offset),
`summary`, `url` (the venue's own ticket/product page when there is one, else an
eventcalendarapp.com page) and a free-text `location.description`. The API pages
(`pages: {current, total}`), so later pages are followed with `&page=N`.

Config:
    {"type": "eventcalendarapp", "url": "<the venue's events page>",
     "calendar_id": 14892, "widget": "<widget uuid>",
     "home": "Honey House", "exclude_titles"?: ["Beekeeping Course"]}

`home` (optional, case-insensitive substring): an event whose location names the
venue's own space emits NO location, so the community's curated `venue` address
pins it (the widget only knows the room's name, which the geocoder can't place).
Anything else keeps its stated location (an off-site class at a partner rooftop).
`exclude_titles` (case-insensitive substrings) drops listings that aren't one-off
events: Astor Apiaries lists its season-long enrolled programs (a 4-class course, a
20-session academy) under their first session's date, the shape the calendar leaves
out everywhere else (Astoria Art Center's COURSE services).
Sources first wired: Astor Apiaries (2026-12-19)."""
from datetime import datetime

from .normalize import FetchResult, called_off, make_event, parse_time

API = "https://api.eventcalendarapp.com/events"
MAX_PAGES = 10


def _clock(iso):
    """'2026-12-21T19:15:00' -> '19:15' (None for a midnight / all-day stamp)."""
    try:
        return parse_time(datetime.fromisoformat(iso))
    except (TypeError, ValueError):
        return None


def fetch(source, http):
    cfg = source["fetch"]
    base = f"{API}?id={cfg['calendar_id']}&widgetUuid={cfg['widget']}"
    home = (cfg.get("home") or "").lower()
    exclude = [t.lower() for t in (cfg.get("exclude_titles") or ())]

    items, page, total = [], 1, 1
    while page <= min(total, MAX_PAGES):
        data = http.get_json(base + (f"&page={page}" if page > 1 else ""))
        items += data.get("events") or []
        total = (data.get("pages") or {}).get("total") or 1
        page += 1

    today = datetime.now().date().isoformat()
    events, excluded = [], 0
    for it in items:
        title = (it.get("summary") or "").strip()
        start = it.get("timezoneStart") or ""
        if not title or start[:10] < today or called_off(title):
            continue
        if any(t in title.lower() for t in exclude):
            excluded += 1
            continue
        where = ((it.get("location") or {}).get("description") or "").strip() or None
        if where and home and home in where.lower():
            where = None
        url = it.get("url") or cfg["url"]
        end = _clock(it.get("timezoneEnd")) if not it.get("isAllDayEvent") else None
        ev = make_event(source, title=title, date_=start[:10],
                        time=None if it.get("isAllDayEvent") else _clock(start),
                        end=end, url=url, location=where, source_url=url,
                        confidence="high")
        if ev:
            events.append(ev)

    note = f"exclude_titles dropped {excluded} listing(s)" if excluded else None
    if not events:
        return FetchResult(note=f"eventcalendarapp: no upcoming events "
                           f"({len(items)} returned by the API)" + (f"; {note}" if note else ""))
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"Upcoming: {soonest['title'][:120]} ({len(events)} listed)",
        "where": cfg["url"].split("/")[2],
        "source_url": cfg["url"],
        "confidence": "high",
    })
