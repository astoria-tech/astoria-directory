"""Bookmanager events fetcher.

Bookmanager is an indie-bookstore website platform (Astoria Bookshop). Its
/events page is a JS SPA with no feed and no JSON-LD, and a `rendered` pass over
it can only link every event to the bare /events page, because the cards are
click handlers, not anchors. The link audit can't confirm an event from that.
But every event has its own page at `<site>/events/<id>`, and the SPA is backed
by a public JSON API that hands us those ids:

    POST https://api.bookmanager.com/customer/session/get
         uuid=<random>, session_id=undefined, log_url=/events, store_id, referrer=
         -> {"session_id": ...}       (list refuses without one)
    POST https://api.bookmanager.com/customer/event/v2/list
         uuid, session_id, log_url=/events, store_id, start_date=YYYYMMDD,
         offset, limit                -> {"rows": [...]}

Both are multipart/form-data with Referer = the store site, exactly as the
browser sends them. Plain HTTP, no headless Chromium (the Pi's scarce resource).
Config: {type: "bookmanager", store_id: <int>, url: "<site>/events", zips?: [...]}.
An offsite event whose address ZIP falls outside the neighborhood (Eventbrite's
NEIGHBORHOOD_ZIPS, or `zips`) is dropped and counted in the note; the shop books
book launches in Brooklyn and Manhattan as well.

Row fields we use (captured live 2026-09-23 from store 237163, and checked
against the rendered per-event pages):
  * `id` — a composite of the event id and the occurrence date
    (3815320261004 = event 38153 on 2026-10-04), so each occurrence of a
    recurring series gets its own id AND its own working page.
  * `date` "YYYYMMDD" + `start_time`/`end_time` "HH:MM:SS" — the store's LOCAL
    wall clock with no zone attached. /events/6261420261005 prints "Monday Oct
    5th, 2026 7:00 PM - 9:30 PM" for date=20261005 start=19:00:00. Build the date
    from the digits and never hand these to anything that Eastern-converts (the
    spothopper "date trap"). `original_date` is the series' FIRST occurrence and
    must not be used.
  * `location_text` — free text. "in-store" / "in store" / "in store, <the
    shop's own address>" / "" for events at the shop; a real venue address for
    offsite events ("QED Astoria, 27-16 23rd Ave, Astoria NY 11105").
"""
import datetime
import re
import uuid
from urllib.parse import urlsplit

from .eventbrite import NEIGHBORHOOD_ZIPS
from .normalize import FetchResult, make_event, parse_time
from .util import EASTERN

API = "https://api.bookmanager.com/customer"
PAGE_SIZE = 50
MAX_PAGES = 10  # 500 events; a bookshop lists a few dozen. Bounds a runaway loop.

# "in-store", "in store", "In Store, 36-19 30th St., Astoria, Queens", "instore"
_IN_STORE = re.compile(r"^\s*in[\s-]?store\b", re.I)
_ZIP = re.compile(r"\b(\d{5})\b")
# leading bracketed flags on titles: "[offsite in Brooklyn!] ", "[SOLD OUT] "
_TITLE_TAGS = re.compile(r"^(\s*\[[^\]]*\]\s*)+")


def _today():
    return datetime.datetime.now(EASTERN).date()


def _date(row):
    """'YYYYMMDD' -> 'YYYY-MM-DD', built from the digits (naive, local)."""
    raw = str(row.get("date") or "")
    if not re.fullmatch(r"\d{8}", raw):
        return None
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"


def _location(row):
    """A venue ONLY for offsite events. At-the-shop events emit None so
    resolve_locations stamps the community's curated `venue` (a scraped
    location, even the shop's own half-address, would block that and could
    fail to geocode — same reasoning as spothopper)."""
    text = " ".join((row.get("location_text") or "").split())
    if not text or _IN_STORE.match(text):
        return None
    return text


def _out_of_area(location, zips):
    """An offsite event whose address carries a ZIP, none of them in the
    neighborhood (the shop books launches in Brooklyn too). Fail-OPEN: in-store
    events have no location and an address without a ZIP is kept, because
    everything here is the shop's own programming, unlike an Eventbrite organizer
    whose feed is citywide by default."""
    if not location:
        return False
    found = _ZIP.findall(location)
    return bool(found) and not any(z in zips for z in found)


def _title(row):
    """Drop leading "[offsite!]" / "[SOLD OUT]" flags: they're shop notes, not
    part of the event name, and they stop dedupe from matching the host venue's
    own listing of the same event (QED lists "A Monday Night Creature Feature")."""
    title = (row.get("title") or "").strip()
    return _TITLE_TAGS.sub("", title).strip() or title


def _list_rows(http, store_id, headers):
    uid = str(uuid.uuid4())
    sess = http.post_json(f"{API}/session/get", {
        "uuid": uid, "session_id": "undefined", "log_url": "/events",
        "store_id": store_id, "referrer": ""}, headers=headers)
    session_id = (sess or {}).get("session_id")
    if not session_id:
        raise ValueError(f"Bookmanager session/get returned no session_id "
                         f"(store_id={store_id})")
    rows = []
    for page in range(MAX_PAGES):
        data = http.post_json(f"{API}/event/v2/list", {
            "uuid": uid, "session_id": session_id, "log_url": "/events",
            "store_id": store_id, "start_date": _today().strftime("%Y%m%d"),
            "offset": page * PAGE_SIZE, "limit": PAGE_SIZE}, headers=headers)
        if data.get("error"):
            raise ValueError(f"Bookmanager event list: {data['error']}")
        batch = data.get("rows") or []
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
    return rows


def fetch(source, http):
    cfg = source["fetch"]
    store_id = int(cfg["store_id"])
    zips = set(cfg.get("zips") or NEIGHBORHOOD_ZIPS)
    page = cfg.get("url") or source.get("url")
    parts = urlsplit(page)
    origin = f"{parts.scheme}://{parts.netloc}"

    rows = _list_rows(http, store_id, {"Referer": origin + "/"})

    events, seen, undated, dropped = [], set(), 0, 0
    for row in rows:
        rid = row.get("id")
        day = _date(row)
        if not rid or not day:
            undated += 1
            continue
        if rid in seen:  # page overlap if the list shifts mid-pagination
            continue
        seen.add(rid)
        url = f"{origin}/events/{rid}"
        location = _location(row)
        if _out_of_area(location, zips):
            dropped += 1
            continue
        all_day = bool(row.get("all_day"))
        # "HH:MM:SS" local; parse_time maps midnight to None ("no clock time")
        ev = make_event(
            source,
            title=_title(row),
            date_=day,
            time=None if all_day else parse_time(row.get("start_time")),
            end=None if all_day else parse_time(row.get("end_time")),
            url=url,
            location=location,
            source_url=url,
            confidence="high",
        )
        if ev:
            events.append(ev)

    out_note = f"{dropped} offsite event(s) outside Astoria/LIC/Sunnyside dropped" \
        if dropped else None
    if not events:
        return FetchResult(note=f"Bookmanager events empty (store_id={store_id}, "
                                f"returned={len(rows)}, undated={undated}, "
                                f"out_of_area={dropped})")

    soonest = min(events, key=lambda e: (e["date"], e["time"] or ""))
    last_activity = {
        "date": soonest["date"],
        "summary": "Upcoming: " + soonest["title"][:120],
        "where": parts.netloc,
        "source_url": soonest["url"],
        "confidence": "high",
    }
    return FetchResult(events=events, last_activity=last_activity, note=out_note)
