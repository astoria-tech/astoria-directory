"""SpotHopper events fetcher.

SpotHopper is a restaurant/bar website platform (a big slice of the venue
long-tail: its sites are the "custom/unknown, no machine-readable calendar"
result probe_venues.py reports). The rendered /entertainment page carries no
feed and no JSON-LD, but the platform backs it with a clean public JSON API:

    https://www.spothopperapp.com/api/spots/<spot_id>/events

The spot id is visible on the venue's own site (the reservations/menu links
carry `spot_id=<id>`). Config: {type: "spothopper", spot_id: <int>,
url: "<the public entertainment page>"} — the page URL is what events link to,
since SpotHopper has no per-event pages.

Two reasons to use the API rather than a `rendered` pass over the HTML:
  * the HTML heading is "Friday August 21st" with NO YEAR, so a rendered scrape
    has to guess the year and gets it wrong across a New Year boundary;
    `event_date` in the API is fully qualified.
  * it's plain cached HTTP — no headless Chromium, which is the scarce resource
    on the Pi (HEADLESS_LIMIT=2).

**Date trap — read before touching `_date()`.** `event_date` looks tz-aware but
isn't: it is the venue's LOCAL calendar day stamped with a bogus midnight-UTC
offset, e.g. "2026-08-21T00:00:00.000+00:00" for a show the site prints as
"Friday August 21st". Handing that whole string to `parse_date` Eastern-converts
it to 20:00 on 2026-08-20 and publishes every event a DAY EARLY. So we slice the
leading "YYYY-MM-DD" and pass that naive date through. The real clock time lives
in the separate, already-local `start_time` ("19:00"). Verified against the
page's own weekday text: the API's 2026-08-21 is indeed a Friday.
"""
from .normalize import FetchResult, make_event, parse_time

API = "https://www.spothopperapp.com/api/spots/{spot_id}/events"


def _date(item):
    """Local calendar date from `event_date`. Deliberately NOT parse_date on the
    full string — see the date trap in the module docstring."""
    raw = item.get("event_date")
    return raw[:10] if isinstance(raw, str) and len(raw) >= 10 else None


# Deliberately NO location is emitted, even though `linked.spots[]` carries an
# address. Two reasons, both checked against the live Sac's Place payload:
#   * the address is stored un-hyphenated ("3511 35th Avenue"), which is not how
#     Queens addresses geocode — that exact string returns nothing, while the
#     canonical "35-11 35th Avenue, Astoria, NY 11106" resolves fine.
#   * the spot's own `latitude`/`longitude` are stale (they still point at Sac's
#     original Broadway & 29th storefront, ~700m from the 35th Ave restaurant).
# Since `resolve_locations` only stamps a community's curated `venue` onto events
# that scraped WITHOUT a location, emitting a bad address would actively BLOCK the
# curation layer and leave the event unpinned. A SpotHopper source is single-venue
# by construction, so set `venue` on the community and let that win.


def fetch(source, http):
    cfg = source["fetch"]
    spot_id = int(cfg["spot_id"])
    page = cfg.get("url")
    data = http.get_json(cfg.get("api_url") or API.format(spot_id=spot_id))

    items = data.get("events") or []
    events, hidden, undated = [], 0, 0
    for item in items:
        # `is_template` rows are the recurrence blueprints behind a series, not
        # things happening on a date; `show_on_website` is the venue's own
        # publish switch (unpublished drafts come back over the API too).
        if item.get("is_template") or not item.get("show_on_website", True):
            hidden += 1
            continue
        day = _date(item)
        if not day:
            undated += 1
            continue
        ev = make_event(
            source,
            title=item.get("name"),
            date_=day,
            # all-day rows carry a meaningless start_time; leave the time blank
            # so enrich/display don't invent a clock time.
            time=None if item.get("all_day") else parse_time(item.get("start_time")),
            url=page,
            location=None,  # see the "no location" note above — `venue` fills it
            source_url=page,
            confidence="high",
        )
        if ev:
            events.append(ev)

    if not events:
        # Same "is it broken or just empty?" split squarespace makes: a working
        # spot with everything unpublished/past reads differently from an API
        # returning nothing at all.
        return FetchResult(note=f"SpotHopper events empty (spot_id={spot_id}, "
                                f"returned={len(items)}, hidden={hidden}, "
                                f"undated={undated})")

    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": "Upcoming: " + soonest["title"][:120],
        "where": (page or "spothopperapp.com").split("/")[2]
                 if page and "//" in page else "spothopperapp.com",
        "source_url": page or API.format(spot_id=spot_id),
        "confidence": "high",
    }
    return FetchResult(events=events, last_activity=last_activity)
