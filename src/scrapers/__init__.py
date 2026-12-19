"""Deterministic source scrapers for the Astoria Community Calendar.

The package holds the fetchers (one module per `fetch.type`) plus the shared
pipeline helpers they and refresh.py use: normalize (event schema, parsing,
dedupe), geocode, http (polite cached client), retain, enrich, paths, util.

Each fetcher takes a `source` dict (a community from sources.json, with its
`fetch` config plus injected `_community`/`_category`) and returns a FetchResult
of normalized events + an optional last_activity signal. Fetchers never raise to
the caller — a failure is captured in FetchResult.error so one dead site can't
sink a whole refresh.
"""
from . import (
    aggregator,
    airtable,
    bookmanager,
    curiousastoria,
    eventbrite,
    eventcalendarapp,
    framer,
    fullcalendar,
    ical,
    igevents,
    jsonld,
    linkedjsonld,
    meetup,
    momaps1,
    nyccb,
    nycparks,
    partiful,
    queenslibrary,
    reddit,
    rendered,
    rss,
    sculpturecenter,
    shopify,
    showpass,
    socrates,
    spothopper,
    sqsproducts,
    squarespace,
    tildastore,
    tribe,
    wixbookings,
    wixevents,
)
from .normalize import FetchResult

# fetch.type -> fetcher module (each exposes fetch(source, http) -> FetchResult)
FETCHERS = {
    "reddit": reddit,
    "jsonld": jsonld,
    "ical": ical,
    "rss": rss,
    "meetup": meetup,
    "squarespace": squarespace,
    "aggregator": aggregator,
    "nycparks": nycparks,
    "framer": framer,
    "fullcalendar": fullcalendar,
    "socrates": socrates,
    "rendered": rendered,
    "ig-events": igevents,
    "wixevents": wixevents,
    "linkedjsonld": linkedjsonld,
    "eventbrite": eventbrite,
    "spothopper": spothopper,
    "nyccb": nyccb,
    "bookmanager": bookmanager,
    "queenslibrary": queenslibrary,
    "tribe": tribe,
    "showpass": showpass,
    "airtable": airtable,
    "partiful": partiful,
    "momaps1": momaps1,
    "sculpturecenter": sculpturecenter,
    "eventcalendarapp": eventcalendarapp,
    "wixbookings": wixbookings,
    "sqsproducts": sqsproducts,
    "shopify": shopify,
    "tildastore": tildastore,
    "curiousastoria": curiousastoria,
}


def fetch(source, http):
    """Dispatch a source to its fetcher. `manual` (and unknown types) return an
    empty result so refresh.py keeps the curated fields as-is."""
    ftype = source.get("fetch", {}).get("type", "manual")
    mod = FETCHERS.get(ftype)
    if mod is None:
        return FetchResult()  # manual / unknown — nothing to scrape
    try:
        result = mod.fetch(source, http)
    except Exception as exc:  # noqa: BLE001 — isolation is the whole point
        result = FetchResult(error=f"{type(exc).__name__}: {exc}")
    if source.get("fetch", {}).get("also"):
        result = _merge_also(source, http, result)
    if result.error and not result.events:
        return result
    # optional fallback fetcher (e.g. ical -> jsonld) when the primary yields no
    # events — whether it came back empty or errored out
    fb = source.get("fetch", {}).get("fallback")
    if fb and not result.events and fb in FETCHERS:
        try:
            alt = FETCHERS[fb].fetch(source, http)
            if alt.events or (alt.last_activity and not result.last_activity):
                return alt
        except Exception:  # noqa: BLE001
            pass
    return result


def _merge_also(source, http, result):
    """Run a source's extra `fetch.also` blocks and fold their events into the
    primary result, for a venue that sells through two channels with partial
    overlap (Mosaic of Ideas: its own class-tickets page AND an Eventbrite
    organizer page that carries a few classes the site doesn't). An extra event is
    dropped when the primary already has an event at the same date + start minute
    (one studio, one class at a time) or the same date + title, so the overlap
    collapses onto the primary copy. Each extra block is isolated like a primary
    fetch; its failure only adds to the note."""
    from .normalize import normalize_title
    events = list(result.events)
    slots = {(e["date"], e.get("time")) for e in events if e.get("time")}
    names = {(e["date"], normalize_title(e.get("title"))) for e in events}
    notes = [result.note] if result.note else []
    for block in source["fetch"]["also"]:
        mod = FETCHERS.get(block.get("type"))
        if mod is None:
            continue
        try:
            extra = mod.fetch(dict(source, fetch=block), http)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"also[{block.get('type')}] failed: {type(exc).__name__}: {exc}")
            continue
        added = 0
        for e in extra.events:
            if ((e["date"], e.get("time")) in slots
                    or (e["date"], normalize_title(e.get("title"))) in names):
                continue
            events.append(e)
            added += 1
            if e.get("time"):
                slots.add((e["date"], e["time"]))
            names.add((e["date"], normalize_title(e.get("title"))))
        notes.append(f"also[{block.get('type')}]: +{added} of {len(extra.events)}"
                     + (f" ({extra.error or extra.note})" if (extra.error or extra.note) else ""))
    last = result.last_activity
    if events and not last:
        soonest = min(events, key=lambda e: e["date"])
        last = {"date": soonest["date"], "summary": "Upcoming: " + soonest["title"][:120],
                "where": (source.get("url") or "").split("/")[2] if "//" in (source.get("url") or "") else "",
                "source_url": source.get("url"), "confidence": "high"}
    return FetchResult(events=events, last_activity=last,
                       error=None if events else result.error,
                       note="; ".join(notes) or None)
