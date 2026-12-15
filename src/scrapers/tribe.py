"""The Events Calendar (WordPress "tribe") REST fetcher.

`?ical=1` is the usual way in for a Tribe site, but the export is capped at one
list page (30 events), so a busy calendar silently stops a week or two out: on
2026-10-11 Museum of the Moving Image's iCal ended at 10/17 while its REST API had
88 events through December. The JSON-LD on a Tribe list page can be worse (the LIC
Partnership's held only 12 stale "ongoing" items). This reads
`/wp-json/tribe/events/v1/events` instead, paged, from today through the window.

Config:
  {"type": "tribe", "url": "https://movingimage.org",          # site root
   "attribute_venue": false,   # true = an aggregator: community = the event's venue
   "exclude_venues": [...],    # case-insensitive substrings of venue names to drop
   "exclude_titles": [...],    # case-insensitive substrings of titles to drop
   "per_page": 20}             # optional; default PER_PAGE

`per_page` (2026-12-15) exists for one slow origin: the LIC Partnership ships ~5 KB per
event, so a 50-event page was ~160-220 KB and intermittently overran the 15s read
timeout (ok one night, ReadTimeout the next). Smaller pages mean more, cheaper
requests; MAX_PAGES still bounds it (6 x 20 = 120 events). Other sources keep 50.

With `attribute_venue` the event is filed under its real host (as the iCal
`aggregator` fetcher does), so the venue-scoped dedupe passes can fold it onto that
venue's own listing, and source order keeps the venue's copy. Start/end are local
wall-clock strings in the site's timezone (`start_date` "2026-10-23 18:30:00").
"""
import datetime
import html
import json

from .normalize import FetchResult, make_event

WINDOW_DAYS = 70
PER_PAGE = 50
MAX_PAGES = 6


def _venue(ev):
    v = ev.get("venue")
    if not isinstance(v, dict) or not v:
        return None, None
    name = html.unescape(v.get("venue") or "").strip() or None
    parts = [name, v.get("address"), v.get("city"), v.get("stateprovince") or v.get("state"),
             v.get("zip")]
    loc = ", ".join(html.unescape(str(p)).strip() for p in parts if p) or None
    return name, loc


def events_from_payload(source, items):
    cfg = source["fetch"]
    ex_v = [s.lower() for s in (cfg.get("exclude_venues") or ())]
    ex_t = [s.lower() for s in (cfg.get("exclude_titles") or ())]
    events, dropped = [], 0
    for it in items:
        title = html.unescape(it.get("title") or "").replace("\xa0", " ").strip()
        name, loc = _venue(it)
        if (any(s in title.lower() for s in ex_t)
                or (name and any(s in name.lower() for s in ex_v))):
            dropped += 1
            continue
        start = (it.get("start_date") or "").strip()
        end = (it.get("end_date") or "").strip()
        date_, time_ = start[:10], None
        if not it.get("all_day") and len(start) >= 16:
            time_ = start[11:16]
        end_t = end[11:16] if (not it.get("all_day") and len(end) >= 16
                               and end[:10] == date_) else None
        src = dict(source)
        if cfg.get("attribute_venue") and name:
            src["_community"] = name
        ev = make_event(src, title=title, date_=date_, time=time_, end=end_t,
                        url=it.get("url"), location=loc, source_url=it.get("url"),
                        confidence="high")
        if ev:
            events.append(ev)
    return events, dropped


def fetch(source, http):
    base = source["fetch"]["url"].rstrip("/")
    per_page = int(source["fetch"].get("per_page") or PER_PAGE)
    today = datetime.date.today()
    end = today + datetime.timedelta(days=WINDOW_DAYS)
    items = []
    for page in range(1, MAX_PAGES + 1):
        url = (f"{base}/wp-json/tribe/events/v1/events?per_page={per_page}&page={page}"
               f"&start_date={today.isoformat()}&end_date={end.isoformat()}")
        data = json.loads(http.get_text(url, accept="application/json"))
        items.extend(data.get("events") or [])
        if page >= int(data.get("total_pages") or 1):
            break
    events, dropped = events_from_payload(source, items)
    note = f"excluded {dropped} listing(s)" if dropped else None
    if not events:
        return FetchResult(note=f"Tribe REST returned no usable events ({len(items)} items)"
                           + (f"; {note}" if note else ""))
    soonest = min(events, key=lambda e: (e["date"], e.get("time") or ""))
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"], "summary": "Upcoming: " + soonest["title"][:120],
        "where": base.split("/")[2], "source_url": base + "/events/",
        "confidence": "high"})
