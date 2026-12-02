"""Squarespace events fetcher: Squarespace event collections return clean JSON
when you append ?format=json to the collection URL — items carry an ms-epoch
startDate, title, fullUrl, and a location block.

A dedicated /events page exposes an `upcoming` array; a calendar-style
collection instead returns a combined `items` array (past + future), which we
fall back to, keeping only what hasn't happened yet. That calendar view is ONE
MONTH per page, so we also follow `pagination.nextPageUrl` once: without it a
month-scoped feed goes empty in the last week of every month (DiWine's Thursday
jazz, carried by Jazz Generation's calendar, read 0 on 2026-09-25 while October
listed five more nights). The next month comes from the page's own `monthFilter`
(the first instant of the month shown), not from `nextPageUrl`: with no `?month=`
on the request Squarespace hands back the CURRENT month there, so following it
re-read November and DiWine, Dominie's and OffCity went blank at every month's end
(2026-11-30). `nextPageUrl` (HTML-unescaped) is only the fallback. An optional
`fetch.filter.contains` narrows a multi-venue feed (e.g. a booking org's
calendar that lists many rooms) down to one venue by case-insensitive substring
match against the event title + its location. Optional `fetch.exclude_titles`
(case-insensitive title substrings, as in the meetup/rendered/tribe fetchers) drops
listings that aren't events, e.g. a bar posting its happy-hour specials."""
import html
import json
from datetime import UTC, datetime
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from .normalize import FetchResult, called_off, make_event, parse_time


def _location(item):
    loc = item.get("location") or {}
    parts = [loc.get("addressTitle"), loc.get("addressLine1")]
    return ", ".join(p for p in parts if p) or None


def _start(item):
    ms = item.get("startDate")
    return (datetime.fromtimestamp(ms / 1000, UTC)
            if isinstance(ms, (int, float)) else None)


def _matches(item, filt):
    """True unless a fetch.filter.contains needle is set and absent from the
    item's title + location."""
    needle = (filt or {}).get("contains", "").strip().lower()
    if not needle:
        return True
    blob = (item.get("title", "") + " "
            + json.dumps(item.get("location") or {})).lower()
    return needle in blob


_NY = ZoneInfo("America/New_York")


def _next_month_query(data):
    """`?month=<name>-<year>&view=calendar` for the month AFTER the one this page
    shows. `monthFilter` (ms epoch, local midnight on the 1st) is the reliable
    marker; `pagination.nextPageUrl` names the current month when the request
    carried no `?month=`, so it is only used when monthFilter is missing."""
    mf = data.get("monthFilter")
    if isinstance(mf, (int, float)):
        shown = datetime.fromtimestamp(mf / 1000, _NY)
        y, m = (shown.year + 1, 1) if shown.month == 12 else (shown.year, shown.month + 1)
        name = datetime(y, m, 1).strftime("%B").lower()
        return f"?month={name}-{y}&view=calendar"
    nxt = (data.get("pagination") or {}).get("nextPageUrl")
    return html.unescape(nxt) if nxt else None


def _next_month_items(data, base, http):
    """A calendar-view collection pages by month. Pull the following month too, so
    the tail of this month isn't all we can see. Best-effort: a failed second page
    just leaves the first page's items."""
    nxt = _next_month_query(data)
    if not nxt or not data.get("items"):
        return []
    url = urljoin(base, nxt)
    try:
        page = http.get_json(url + ("&" if "?" in url else "?") + "format=json")
    except Exception:  # noqa: BLE001 — a later page failing keeps what we already have
        return []
    return list((page or {}).get("items") or [])


def fetch(source, http):
    cfg = source["fetch"]
    base = cfg["url"]
    filt = cfg.get("filter")
    sep = "&" if "?" in base else "?"
    data = http.get_json(base + sep + "format=json")

    # A /events collection exposes `upcoming`; a calendar collection returns a
    # combined `items` (past + future) instead — keep only future dates there.
    items = data.get("upcoming")
    if not items:
        now = datetime.now(UTC)
        pool = list(data.get("items") or [])
        pool += _next_month_items(data, base, http)
        seen, items = set(), []
        for it in pool:
            key = (it.get("id") or it.get("fullUrl"), it.get("startDate"))
            if key in seen:
                continue
            seen.add(key)
            if (s := _start(it)) and s >= now:
                items.append(it)

    exclude = [t.lower() for t in (cfg.get("exclude_titles") or ())]
    events, excluded = [], 0
    for item in items:
        if not _matches(item, filt) or called_off(item.get("title")):
            continue
        if exclude and any(t in (item.get("title") or "").lower() for t in exclude):
            excluded += 1
            continue
        start = _start(item)
        full = item.get("fullUrl")
        url = urljoin(base, full) if full else base
        ev = make_event(
            source,
            title=item.get("title"),
            date_=start,
            time=parse_time(start),
            url=url,
            location=_location(item),
            source_url=url,
            confidence="high",
        )
        if ev:
            events.append(ev)

    note = f"exclude_titles dropped {excluded} listing(s)" if excluded else None
    if not events:
        # `past` is the field that tells genuinely-empty from broken: a working
        # collection with past=30/upcoming=0 just has nothing scheduled, while
        # past=0 too means the collection isn't returning anything at all. Without
        # it a /curate pass has to re-probe every empty source by hand to decide.
        return FetchResult(note=f"Squarespace events collection empty "
                           f"(upcoming={len(data.get('upcoming') or [])}, "
                           f"past={len(data.get('past') or [])}, "
                           f"items={len(data.get('items') or [])}, "
                           f"filter={(filt or {}).get('contains')!r})"
                           + (f"; {note}" if note else ""))
    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": "Upcoming: " + soonest["title"][:120],
        "where": base.split("/")[2],
        "source_url": base,
        "confidence": "high",
    }
    return FetchResult(events=events, last_activity=last_activity, note=note)
