"""Aggregator fetcher: an Astoria-wide event calendar (e.g. events.qns.com, which
runs The Events Calendar) exposed as an iCal feed. Unlike a single-org source,
each event here belongs to a different venue, so we attribute it to its real host
(from the iCal LOCATION) and map its iCal CATEGORIES to one of our category ids —
rather than labelling everything with the aggregator's name.

An optional `scope` block gates events geographically, with the same shape and
fail-closed rule as the jsonld fetcher's (`jsonld._in_scope`):

    "fetch": {"type": "aggregator", "url": "...?ical=1",
              "scope": {"zips": ["11101", ...], "contains": [", Astoria,", ...]}}

An aggregator's "Astoria" page is the aggregator's idea of Astoria: events.qns.com
filed Queens County Farm Museum's "Halloween on the Farm" (Floral Park, no ZIP)
under it on 2026-10-22. The scope keeps an event whose address carries a
neighborhood ZIP or names a neighborhood as its city (", Astoria," rather than a
bare "Astoria", which an Astoria Blvd address in East Elmhurst would also match),
and drops everything else, counting the drops in the note. Omit `scope` and nothing is filtered."""
from icalendar import Calendar

from .jsonld import _in_scope
from .normalize import FetchResult, make_event, map_category, parse_time


def _category(comp, default):
    cats = comp.get("CATEGORIES")
    if not cats:
        return default
    return map_category(cats.to_ical().decode("utf-8", "ignore"), default)


def _venue(location, fallback):
    """The venue name is the part of LOCATION before the street address."""
    if not location:
        return fallback
    return str(location).split(",")[0].strip() or fallback


def fetch(source, http):
    url = source["fetch"]["url"]
    text = http.get_text(url, accept="text/calendar")
    cal = Calendar.from_ical(text)
    default_cat = source.get("_category") or "neighborhood"

    events = []
    for comp in cal.walk("VEVENT"):
        dtstart = comp.get("DTSTART")
        start = dtstart.dt if dtstart is not None else None
        location = str(comp.get("LOCATION") or "") or None
        ev = make_event(
            source,
            title=str(comp.get("SUMMARY") or ""),
            date_=start,
            time=parse_time(start),
            url=str(comp.get("URL") or "") or source.get("url"),
            location=location,
            source_url=str(comp.get("URL") or "") or url,
            confidence="medium",  # second-hand via an aggregator
        )
        if not ev:
            continue
        ev["community"] = _venue(location, source["name"])
        ev["category"] = _category(comp, default_cat)
        events.append(ev)

    scope = source["fetch"].get("scope")
    dropped = 0
    if scope:
        kept = [e for e in events if _in_scope(e.get("location"), scope)]
        dropped = len(events) - len(kept)
        events = kept

    if not events:
        return FetchResult(note=f"aggregator iCal yielded no events "
                           f"({len(list(cal.walk('VEVENT')))} VEVENTs"
                           f"{f', {dropped} out of scope' if dropped else ''})")
    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming Astoria events listed",
        "where": url.split("/")[2],
        "source_url": url,
        "confidence": "high",
    }
    note = (f"scope gate dropped {dropped} out-of-neighborhood event(s)"
            if dropped else None)
    return FetchResult(events=events, last_activity=last_activity, note=note)
