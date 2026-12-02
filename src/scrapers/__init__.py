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
    eventbrite,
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
    showpass,
    socrates,
    spothopper,
    squarespace,
    tribe,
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
        return FetchResult(error=f"{type(exc).__name__}: {exc}")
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
