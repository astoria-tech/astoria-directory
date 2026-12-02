"""ig-events fetcher: pulls LLM-extracted Instagram events from the local ig-parser
service (127.0.0.1:3001) and attributes each to its HOST VENUE.

ig-parser reads aggregator/curator IG accounts (Astoria Live, We Heart Astoria) and
single venues; every event it emits already carries the real venue in `location`. So
— exactly like the `aggregator` fetcher — we label each event by its venue, NOT by
the Instagram handle, map a category from the title, and let cross-source dedupe (by
title + date + community) collapse anything we already scrape directly (e.g. Astoria
Live's "Trivia Tuesday @ The Bonnie" folds into our direct Bonnie source). The IG
handle survives only as provenance in `url`/`source_url`. An aggregator is a source
of venues, never a group of its own.

An optional `exclude` list drops events whose location matches any fragment — for a
tracked account that also plays outside the neighborhood (the Astoria Music
Collective runs a Herald Square/Greeley Plaza summer series alongside its Astoria
residencies). Note this is **fail-OPEN**, the opposite of the `jsonld` `scope` gate:
that one guards a single organizer's feed where an allow-list is knowable, whereas
ig-events spans every venue every tracked handle mentions, so an allow-list would be
unmaintainable and would silently drop real Astoria events. Name what to exclude.

`exclude_cities` does the same against ig-parser's structured `city` field, matched
whole (case-insensitive). It exists because @astoriachess re-posts Manhattan
community events (a Washington Heights jam, an East Village bike co-op) that carry
no Astoria fragment to name in advance but always come back with city "New York".
Also fail-open: an event with no city is kept."""
from .normalize import FetchResult, make_event, map_category, parse_time


def _location(loc):
    """From ig-parser's {name,address,city,state} → (geocodable string, venue name)."""
    if not loc:
        return None, None
    name = (loc.get("name") or "").strip()
    rest = ", ".join(p for p in (loc.get("address"), loc.get("city")) if p)
    full = ", ".join(p for p in (name, rest) if p)
    return (full or None), (name or None)


def fetch(source, http):
    url = source["fetch"].get("url", "http://127.0.0.1:3001/api/upcoming")
    items = http.get_json(url)
    default_cat = source.get("_category") or "neighborhood"

    exclude = [f.lower() for f in (source["fetch"].get("exclude") or ())]
    cities = {c.strip().lower() for c in (source["fetch"].get("exclude_cities") or ())}
    events, excluded = [], 0
    for it in items:
        loc_str, venue = _location(it.get("location"))
        if exclude and loc_str and any(f in loc_str.lower() for f in exclude):
            excluded += 1
            continue
        city = ((it.get("location") or {}).get("city") or "").strip().lower()
        if city and city in cities:
            excluded += 1
            continue
        dt = it.get("dateTime")
        ev = make_event(
            source,
            title=it.get("title", ""),
            date_=dt,
            time=parse_time(dt),
            end=parse_time(it.get("endTime")),
            url=it.get("eventUrl") or source.get("url"),
            location=loc_str,
            source_url=it.get("eventUrl") or url,
            confidence=it.get("confidence") or "medium",
        )
        if not ev:
            continue
        ev["community"] = venue or source["name"]      # host venue, not the IG handle
        ev["category"] = map_category(it.get("title", ""), default_cat)
        # Which IG account this came from. Kept ONLY so dedupe can prefer a group's
        # own post over a curator account re-posting the same event in different
        # words (see prefer_primary_over_curator); refresh.py strips it before the
        # artifact is written, so it never reaches the served schema.
        ev["_ig_source"] = (it.get("source") or "").lstrip("@").lower()
        events.append(ev)

    if not events:
        return FetchResult(note="ig-parser returned no upcoming events")
    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": f"{len(events)} events surfaced via ig-parser (Instagram)",
        "where": "ig-parser",
        "source_url": source.get("url", url),
        "confidence": "medium",
    }
    note = (f"exclude list dropped {excluded} out-of-neighborhood event(s)"
            if excluded else None)
    return FetchResult(events=events, last_activity=last_activity, note=note)
