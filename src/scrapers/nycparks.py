"""NYC Parks fetcher: the official NYC Parks events RSS carries structured fields
(event_startdate/starttime, event_parknames, event_categories) and a specific
event-page link per item. We filter the city-wide feed to Astoria + Long Island
City parks and attribute each event to its park."""
import feedparser

from .normalize import FetchResult, make_event, map_category, parse_date, parse_time

# In-scope parks/greenspaces (lowercased). An item is kept if it mentions
# "astoria" or names one of these.
#
# SCOPE: Astoria **and Long Island City** — matching the neighborhood ZIP gate
# the `eventbrite`/`jsonld` fetchers already use, minus Sunnyside/Woodside.
# The feed is city-wide (~1,500 items, ~197 distinct park names per run), so
# every entry here must be specific enough that it can only ever match its own
# park; check a new name against the live feed's distinct park names before
# adding it. Renamed from ASTORIA_PARKS on 2026-08-21 when LIC came into scope —
# the old name would have been a lie, and it has never had a caller outside this
# module.
SCOPE_PARKS = {
    "astoria park", "socrates sculpture park", "rainey park", "athens square",
    "hoyt playground", "whitey ford field", "two coves", "ralph demarco park",
    "astoria heights playground", "goodwill park", "sirius dog run",
    "charybdis playground", "astoria pool", "scleafl", "shore boulevard",
    # A.R.R.O.W. Field House (35-30 35th St, Astoria NY 11106) is the one
    # Astoria park whose NAME never says "Astoria" — the acronym stands for
    # Astoria Residents Reclaiming Our World. Without it the feed's Astoria
    # "Movies Under the Stars" screenings held there were silently dropped.
    # Both spellings: the RSS writes "A.R.R.O.W.", the Parks site slug is
    # "arrow-field-house". No other NYC park name contains "arrow".
    "a.r.r.o.w. field house", "arrow field house",
    # Long Island City (added 2026-08-21). Same problem as A.R.R.O.W.: none of
    # these names contains "astoria", so the blob test dropped every one of
    # their events. ZIPs are from NYC Open Data's Parks Properties dataset
    # (enfh-gkve), not guessed; each string matches exactly ONE of the feed's
    # distinct park names.
    "queensbridge park",           # 40-50 Vernon Blvd, 11101
    "dutch kills playground",      # 36-11 28th St, 11106 (Dutch Kills)
    "hunter's point south park",   # 52-10 Center Blvd, 11101
    # Deliberately NOT here: Torsney Playground (11104, Sunnyside) and
    # Lawrence Virgilio Playground / Doughboy Park (11377, Woodside). Scope is
    # Astoria + LIC only; widening past that is a decision, not a bug fix.
}


def _in_scope(entry):
    parks = (entry.get("event_parknames") or "").lower()
    blob = (entry.get("title", "") + " " + parks + " " +
            (entry.get("event_location") or "")).lower()
    if "astoria" in blob:
        return True
    return any(p in parks for p in SCOPE_PARKS)


def fetch(source, http):
    url = source["fetch"]["url"]
    text = http.get_text(url, accept="application/rss+xml, */*")
    feed = feedparser.parse(text)

    events = []
    for entry in feed.entries:
        if not _in_scope(entry):
            continue
        park = (entry.get("event_parknames") or "").split(",")[0].strip()
        date_ = entry.get("event_startdate") or parse_date(entry.get("link", ""))
        ev = make_event(
            source,
            title=entry.get("title"),
            date_=date_,
            time=parse_time(entry.get("event_starttime")),
            url=entry.get("link"),
            location=entry.get("event_location") or park or None,
            source_url=entry.get("link"),
            confidence="high",
        )
        if not ev:
            continue
        ev["community"] = park or source["name"]
        ev["category"] = map_category(entry.get("event_categories", ""),
                                      source.get("_category") or "parks")
        events.append(ev)

    if not events:
        return FetchResult(note=f"no Astoria/LIC park events in feed "
                           f"({len(feed.entries)} total entries scanned)")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events in Astoria & LIC parks",
        "where": "nycgovparks.org",
        "source_url": url,
        "confidence": "high",
    })
