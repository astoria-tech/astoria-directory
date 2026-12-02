"""Meetup fetcher: Meetup's web pages are fully client-rendered (no event JSON-LD
in the HTML), but every group still exposes a public iCal feed at
/<group>/events/ical/. We parse that for real upcoming events.

Optional `exclude_titles` (case-insensitive substrings) drops listings a group
keeps on its calendar but isn't running: Mindful Astoria leaves its Monday 8pm
sit up every week titled "*PAUSED UNTIL FURTHER NOTICE*: ...". Dropped count
goes in the note so a curate pass can see the filter is doing something.

Optional `include_titles` is the allow-list mirror, for a CITYWIDE group with one
Astoria session: Shut Up & Write! NYC runs a dozen locations off one calendar, and
only the "[Astoria, Queens]" listing belongs here. Fail-closed: anything not
matching is dropped (counted in the note), so a new out-of-area location never
leaks onto the calendar."""
from icalendar import Calendar

from .normalize import FetchResult, make_event, parse_time


def fetch(source, http):
    base = source["fetch"]["url"].rstrip("/")
    ical_url = base + "/events/ical/"
    text = http.get_text(ical_url, accept="text/calendar")
    cal = Calendar.from_ical(text)

    exclude = [t.lower() for t in (source["fetch"].get("exclude_titles") or ())]
    include = [t.lower() for t in (source["fetch"].get("include_titles") or ())]
    events, excluded, outside = [], 0, 0
    for comp in cal.walk("VEVENT"):
        summary = str(comp.get("SUMMARY") or "")
        if exclude and any(t in summary.lower() for t in exclude):
            excluded += 1
            continue
        if include and not any(t in summary.lower() for t in include):
            outside += 1
            continue
        dtstart = comp.get("DTSTART")
        start = dtstart.dt if dtstart is not None else None
        ev = make_event(
            source,
            title=summary,
            date_=start,
            time=parse_time(start),
            url=str(comp.get("URL") or "") or base + "/events/",
            location=str(comp.get("LOCATION") or "") or None,
            source_url=base + "/events/",
            confidence="high",
        )
        if ev:
            events.append(ev)

    notes = []
    if excluded:
        notes.append(f"exclude_titles dropped {excluded} listing(s)")
    if outside:
        notes.append(f"include_titles skipped {outside} other listing(s)")
    note = "; ".join(notes) or None
    if not events:
        return FetchResult(note="Meetup group iCal has no upcoming events scheduled"
                           + (f" ({note})" if note else ""))
    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": "Next event: " + soonest["title"][:120],
        "where": "meetup.com",
        "source_url": base + "/events/",
        "confidence": "high",
    }
    return FetchResult(events=events, last_activity=last_activity, note=note)
