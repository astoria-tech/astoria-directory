"""Eventbrite organizer fetcher (list -> detail JSON-LD) with a neighborhood ZIP
gate. An Eventbrite organizer page (`/o/<slug>-<id>`) lists its upcoming events
as `/e/<slug>-tickets-<id>` links (embedded in server data, not anchors, so we
regex them out of the raw HTML); each event page carries a schema.org `Event`
JSON-LD (name, tz-aware startDate, street address incl. ZIP), so we reuse the
shared `jsonld.harvest` on each — the list->detail pattern of linkedjsonld/wixevents.

The wrinkle: organizers like Brolly Dating run events across the whole city, but
we only want the ones in Astoria / Long Island City / Sunnyside. A text match on
"Astoria" would MISS them — Eventbrite writes the address as "Queens, NY 11105",
no neighborhood word — so we gate on the address ZIP instead. Fail-closed: an
event whose location doesn't parse, or sits outside the allowed ZIPs, is dropped
(the rule is "accept only in-neighborhood"). The dropped count goes in the note.

Recurring SERIES (Sissy McGinty's Karaoke Fridays / Open Mic): a series page's
JSON-LD `startDate` is the series' FIRST occurrence, years back, so taken at face
value the event is dropped as past and the card's last_activity looks dormant. The
page's server data carries `"isSeries":true` and `nextAvailableSession` (the next
night, as venue-local ISO), so a series publishes that one date instead; the
6-hourly refresh rolls it forward and `retain` keeps the night once it starts. A
series with no next session publishes nothing (counted in the note) rather than the
stale first date.

Cancelled / postponed events (2026-12-15): Eventbrite keeps a cancelled event's page
up — and listed on the organizer page — with a "Cancelled" badge, and the JSON-LD
says so in `eventStatus` ("https://schema.org/EventCancelled"; a postponed one is
"…/EventPostponed", which schema.org defines as "no new date set", so its startDate
is a date it won't happen on). Nothing read that field, so Mosaic of Ideas' cancelled
"Candle Making" stayed on the calendar. Both statuses are now dropped and counted in
the note. A rescheduled event (`EventRescheduled`) carries its NEW startDate and is kept.

Config: {"type": "eventbrite", "url": "<organizer page url>",
         "zips"?: ["11101", ...]}  # zips overrides the default neighborhood set
"""
import re

from . import jsonld
from .normalize import FetchResult
from .rendered import absolutize_url

# Astoria (11102/03/05/06), Long Island City (11101/09), Sunnyside (11104).
NEIGHBORHOOD_ZIPS = {"11101", "11102", "11103", "11104", "11105", "11106", "11109"}

_EVENT_RE = re.compile(r"/e/[a-z0-9%-]+-tickets-\d+")
_ZIP_RE = re.compile(r"\b(\d{5})\b")
# The organizer page's server data states its own upcoming count. Zero means the
# page is fine and the organizer simply has nothing scheduled (Halsey's, Sep 2026).
_NO_UPCOMING_RE = re.compile(r'"upcomingEventsTotal"\s*:\s*0\b')
_IS_SERIES_RE = re.compile(r'"isSeries"\s*:\s*true\b')
# venue-local wall clock; the trailing UTC offset is ignored on purpose
# schema.org eventStatus on the detail page's JSON-LD; slashes may be JSON-escaped
_OFF_STATUS_RE = re.compile(
    r'"eventStatus"\s*:\s*"(?:https?:\\?/\\?/schema\.org\\?/)?(EventCancelled|EventPostponed)"')
_NEXT_SESSION_RE = re.compile(
    r'"nextAvailableSession"\s*:\s*"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})')


def _next_session(detail):
    """(date, time) of a series page's next session; None when the page isn't a
    series, (None, None) when it is one with nothing upcoming."""
    if not _IS_SERIES_RE.search(detail):
        return None
    m = _NEXT_SESSION_RE.search(detail)
    return (m.group(1), m.group(2)) if m else (None, None)


def _in_neighborhood(location, zips):
    """Keep an event only if its address carries an allowed ZIP. Fail-closed: a
    missing/unparseable location returns False."""
    if not location:
        return False
    return any(z in zips for z in _ZIP_RE.findall(location))


def fetch(source, http):
    cfg = source["fetch"]
    org_url = cfg["url"]
    zips = set(cfg.get("zips") or NEIGHBORHOOD_ZIPS)

    html = http.get_text(org_url)
    seen, urls = set(), []
    for path in _EVENT_RE.findall(html):
        url = absolutize_url(org_url, path)
        if url not in seen:
            seen.add(url)
            urls.append(url)
    if not urls:
        if _NO_UPCOMING_RE.search(html):
            return FetchResult(note="organizer has no upcoming events scheduled "
                               "(upcomingEventsTotal=0)")
        return FetchResult(note="no /e/ event links on the organizer page "
                           "(Eventbrite layout may have changed)")

    events, seen_ev, dropped, ended, off = [], set(), 0, 0, 0
    for url in urls:
        try:
            detail = http.get_text(url)
        except Exception:  # noqa: BLE001 — one dead detail page shouldn't sink the run
            continue
        if _OFF_STATUS_RE.search(detail):
            off += 1          # cancelled/postponed: the page stays up, the event doesn't
            continue
        session = _next_session(detail)
        for ev in jsonld.harvest(detail, source):
            if not _in_neighborhood(ev.get("location"), zips):
                dropped += 1
                continue
            if session is not None:
                if not session[0]:
                    ended += 1
                    continue
                ev["date"], ev["time"] = session
                ev.pop("end", None)  # JSON-LD endDate is the whole series' end
            key = (ev.get("date"), (ev.get("title") or "").lower())
            if key in seen_ev:
                continue
            seen_ev.add(key)
            # the detail page IS the event's own page — link there
            ev["url"] = url
            ev["source_url"] = url
            events.append(ev)

    notes = []
    if ended:
        notes.append(f"{ended} recurring series with no upcoming session skipped")
    if off:
        notes.append(f"{off} cancelled/postponed event(s) skipped")
    ended_note = "; ".join(notes) or None
    if not events:
        if (ended or off) and not dropped:
            return FetchResult(note=ended_note)
        return FetchResult(note=f"{len(urls)} events on the organizer page, none in "
                           f"Astoria/LIC/Sunnyside ({dropped} out-of-area dropped)"
                           + (f"; {ended_note}" if ended_note else ""))
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=ended_note, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming in-neighborhood event"
                   + ("s" if len(events) != 1 else ""),
        "where": org_url.split("/")[2],
        "source_url": org_url,
        "confidence": "high",
    })
