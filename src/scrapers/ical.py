"""iCal fetcher: the cleanest source when a site exposes a .ics feed (common with
WordPress "The Events Calendar" via ?ical=1). Parses VEVENTs into dated events.

Optional `fetch.exclude_titles` (case-insensitive SUMMARY substrings) drops
listings that aren't open to the public, mirroring the meetup/rendered/tribe
fetchers — e.g. Astoria Center of Israel's feed carries its enrolled Hebrew
School classes alongside the services and programs anyone can attend.

Recurring series are expanded (2026-12-01). A feed may publish a still-running
weekly class as ONE VEVENT anchored on its first date plus an RRULE; reading only
DTSTART dated the whole series in the past, so it vanished from the calendar.
`recurring_ical_events` expands RRULE + RDATE, drops EXDATEs, applies
RECURRENCE-ID overrides (a moved or retitled session) and respects TZID, over
today .. today + `fetch.expand_weeks` (default 10, the refresh window).
Non-recurring VEVENTs are still read in full, past ones included, as before."""
from datetime import datetime, timedelta

import recurring_ical_events
from icalendar import Calendar

from .normalize import FetchResult, _eastern, make_event, parse_time

EXPAND_WEEKS = 10  # matches refresh.WINDOW_WEEKS


def _is_series_part(comp):
    return any(comp.get(k) is not None for k in ("RRULE", "RDATE", "RECURRENCE-ID"))


def _components(cal, today, weeks):
    """Every VEVENT to emit: single events as published, recurring series as their
    occurrences inside the window (overrides and exclusions applied). The two sets
    are split by UID, so a single event never comes back twice."""
    series = [c for c in cal.walk("VEVENT") if _is_series_part(c)]
    series_uids = {str(c.get("UID") or "") for c in series}
    out = []
    if series:
        end = today + timedelta(weeks=weeks, days=1)
        out = [occ for occ in recurring_ical_events.of(cal).between(today, end)
               if str(occ.get("UID") or "") in series_uids]
    out += [c for c in cal.walk("VEVENT") if str(c.get("UID") or "") not in series_uids]
    return out


def fetch(source, http, today=None):
    url = source["fetch"]["url"]
    text = http.get_text(url, accept="text/calendar")
    cal = Calendar.from_ical(text)
    exclude = [t.lower() for t in (source["fetch"].get("exclude_titles") or ())]
    if today is None:
        today = _eastern(datetime.now().astimezone()).date()
    weeks = int(source["fetch"].get("expand_weeks") or EXPAND_WEEKS)

    events, excluded = [], 0
    for comp in _components(cal, today, weeks):
        if exclude and any(t in str(comp.get("SUMMARY") or "").lower() for t in exclude):
            excluded += 1
            continue
        dtstart = comp.get("DTSTART")
        start = dtstart.dt if dtstart is not None else None
        dtend = comp.get("DTEND")
        end = dtend.dt if dtend is not None else None
        ev = make_event(
            source,
            title=str(comp.get("SUMMARY") or ""),
            date_=start,
            time=parse_time(start),
            end=parse_time(end),
            url=str(comp.get("URL") or "") or None,
            location=str(comp.get("LOCATION") or "") or None,
            source_url=url,
            confidence="high",
        )
        if ev:
            events.append(ev)

    note = f"exclude_titles dropped {excluded} listing(s)" if excluded else None
    if not events:
        n = len(list(cal.walk("VEVENT")))
        return FetchResult(note=note or f"iCal parsed but yielded no usable events "
                           f"({n} VEVENTs, none dated in-title)")
    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": "Upcoming: " + soonest["title"][:120],
        "where": url.split("/")[2],
        "source_url": url,
        "confidence": "high",
    }
    return FetchResult(events=events, last_activity=last_activity, note=note)
