"""Partiful host-profile fetcher (profile list -> per-event detail) with a
neighborhood gate. For an org that publishes its events on Partiful rather than
its own site (Malikah: its Squarespace /events page is one stale hardcoded block
plus a "see more events on Partiful" button).

A public profile (`partiful.com/u/<id>`) is a Next.js page whose `__NEXT_DATA__`
carries `initialPublishedEvents`: every event the host ever published (Malikah:
123), each with title, UTC `startDate`/`endDate` and `timezone`, but NO location.
So we take only the upcoming ones from that list (no point fetching 120 past
pages every run) and read each one's `/e/<id>` page for where it is.

Where it is comes from the detail page's own `__NEXT_DATA__` event, not its
JSON-LD: Partiful only emits Event JSON-LD when the address is public, so an
event whose host hides the address until you RSVP would vanish entirely if we
harvested JSON-LD. The event's location is one of:
  - `location` / `locationInfo.value` — a freeform string ("25-61 Steinway St,
    Queens, NY 11103");
  - `locationInfo.mapsInfo` — structured `name` + `addressLines`;
  - hidden — `addressLines` empty, only `approximateLocation`/`neighborhood`
    ("Astoria, NY"). We publish it WITHOUT a location (a neighborhood centroid
    would be a wrong pin) and the map lists it under "Online & elsewhere".

Gate (hosts run events citywide — Malikah also does Met trips): an event with
an address is kept only if its ZIP is in the neighborhood set (the eventbrite
rule); a hidden-address event is kept only if Partiful's neighborhood names one
of ours. Fail-closed either way; the dropped count goes in the note.

Config: {"type": "partiful", "url": "https://partiful.com/u/<profile id>",
         "zips"?: [...], "neighborhoods"?: [...]}
Events link to their own `/e/<id>` page.
"""
import datetime
import json
import re
import zoneinfo

from .eventbrite import NEIGHBORHOOD_ZIPS, _in_neighborhood
from .normalize import FetchResult, called_off, make_event

BASE = "https://partiful.com"
NEIGHBORHOODS = ("astoria", "long island city", "sunnyside", "ditmars")
_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_ET = zoneinfo.ZoneInfo("America/New_York")


def _next_data(html):
    m = _NEXT_RE.search(html or "")
    if not m:
        return None
    try:
        return json.loads(m.group(1))["props"]["pageProps"]
    except (ValueError, KeyError, TypeError):
        return None


def _local(iso, tz):
    """'2026-10-23T22:30:00.000Z' -> aware datetime in the event's zone."""
    if not iso:
        return None
    try:
        dt = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    try:
        zone = zoneinfo.ZoneInfo(tz) if tz else _ET
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        zone = _ET
    return dt.astimezone(zone)


def location_of(event):
    """(address or None, neighborhood text) from a detail page's event record."""
    info = event.get("locationInfo") or {}
    maps = info.get("mapsInfo") or {}
    lines = [s for s in (maps.get("addressLines") or []) if s]
    if lines:
        addr = ", ".join(([maps["name"]] if maps.get("name") else []) + lines)
    else:
        addr = info.get("value") or event.get("location") or None
    hood = " ".join(filter(None, [info.get("neighborhood"),
                                  maps.get("approximateLocation")]))
    return addr, hood


def keep(addr, hood, zips, hoods):
    if addr:
        return _in_neighborhood(addr, zips)
    return any(h in (hood or "").lower() for h in hoods)


def upcoming(profile, now):
    """Upcoming (not yet started, not cancelled) events from a profile's
    pageProps, soonest first. Pure; unit-testable."""
    out = []
    for ev in profile.get("initialPublishedEvents") or ():
        start = _local(ev.get("startDate"), ev.get("timezone"))
        if not start or start < now or not ev.get("id"):
            continue
        if (ev.get("status") or "PUBLISHED") != "PUBLISHED" or called_off(ev.get("title")):
            continue
        out.append((start, ev))
    out.sort(key=lambda p: p[0])
    return out


def fetch(source, http, now=None):
    cfg = source["fetch"]
    profile_url = cfg["url"]
    zips = set(cfg.get("zips") or NEIGHBORHOOD_ZIPS)
    hoods = tuple(h.lower() for h in (cfg.get("neighborhoods") or NEIGHBORHOODS))
    now = now or datetime.datetime.now(_ET)

    profile = _next_data(http.get_text(profile_url))
    if profile is None or "initialPublishedEvents" not in profile:
        return FetchResult(note="no initialPublishedEvents on the profile page "
                           "(Partiful layout may have changed)")
    todo = upcoming(profile, now)
    if not todo:
        return FetchResult(note=f"no upcoming events on the profile "
                           f"({len(profile['initialPublishedEvents'])} published, all past)")

    events, dropped = [], 0
    for start, ev in todo:
        url = f"{BASE}/e/{ev['id']}"
        try:
            detail = (_next_data(http.get_text(url)) or {}).get("event") or {}
        except Exception:  # noqa: BLE001 — one dead detail page shouldn't sink the run
            detail = {}
        addr, hood = location_of(detail)
        if not keep(addr, hood, zips, hoods):
            dropped += 1
            continue
        end = _local(ev.get("endDate") or detail.get("endDate"), ev.get("timezone"))
        row = make_event(source, title=ev.get("title") or "", date_=start.date(),
                         time=start.strftime("%H:%M"),
                         end=end.strftime("%H:%M") if end and end > start else None,
                         url=url, location=addr, source_url=url, confidence="high")
        if row:
            events.append(row)

    note = f"{dropped} out-of-area event(s) dropped" if dropped else None
    if not events:
        return FetchResult(note=f"{len(todo)} upcoming on the profile, none in "
                           f"Astoria/LIC/Sunnyside ({dropped} out-of-area dropped)")
    soonest = events[0]
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": "Next: " + soonest["title"][:120],
        "where": "partiful.com",
        "source_url": soonest["url"],
        "confidence": "high",
    })
