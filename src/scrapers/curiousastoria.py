"""Curious Astoria fetcher: a resident-run guide (curiousastoria.com) whose
"More this month" page lists the month's picks as static `article.event-card`s,
each with a category (`p.event-category[data-category]`: make, watch, explore, …),
an ISO start and end (`<time datetime>`), a title, a venue name
(`p.event-location`) and an "Event details →" link to the HOST's own page.

It is a CURATOR, so it is wired like the `aggregator` and `ig-events` fetchers:
each event is attributed to its HOST VENUE (community = the card's venue name, with
`venue_aliases` mapping spelling variants onto the communities we carry), it links
to the host's page rather than to Curious Astoria, and it is marked medium
confidence. Cross-source dedupe (title + date + venue) then folds every pick a host
already publishes itself into the host's own copy, and what survives is what we
don't otherwise reach. Read it as gap-filling, not as a primary source.

The category filter is client-side on the site (every card is in the HTML), so the
`categories` config does it here.

Config: {"type": "curiousastoria", "url": "https://curiousastoria.com/more-this-month",
         "categories": ["make"], "category"?: "arts"}
`category` is the calendar category for picks whose title maps to none (the source
itself sits under local media).
Wired 2026-12-19 from a "Suggest a source" form asking for all "Make" events."""
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from .normalize import FetchResult, called_off, make_event, map_category, parse_time
from .rendered import absolutize_url, clean_url


def _clock(iso):
    try:
        return parse_time(datetime.fromisoformat(iso))
    except (TypeError, ValueError):
        return None


def _gcal_location(card):
    """The card's "Add to Google Calendar" link carries a fuller, geocodable
    location ("AlterWork Studios, Astoria, NY") than the visible venue line."""
    a = card.select_one("a.calendar-add[href]")
    if not a:
        return None
    return (parse_qs(urlparse(a["href"]).query).get("location") or [None])[0]


def fetch(source, http):
    cfg = source["fetch"]
    url = cfg["url"]
    wanted = {c.lower() for c in (cfg.get("categories") or [])}
    soup = BeautifulSoup(http.get_text(url), "lxml")
    cards = soup.select("article.event-card")
    default_cat = cfg.get("category") or source.get("_category") or "arts"
    today = datetime.now().date().isoformat()

    events, other = [], 0
    for card in cards:
        cat_el = card.select_one(".event-category")
        cat = (cat_el.get("data-category") or "").lower() if cat_el else ""
        if wanted and cat not in wanted:
            other += 1
            continue
        title_el = card.select_one("h2 a, h2")
        title = " ".join(title_el.get_text(" ", strip=True).split()) if title_el else ""
        times = [t.get("datetime") for t in card.select("time[datetime]") if t.get("datetime")]
        if not title or not times or called_off(title):
            continue
        start = times[0]
        if start[:10] < today:
            continue
        end = times[-1] if len(times) > 1 and times[-1] != start else None
        venue_el = card.select_one(".event-location")
        venue = " ".join(venue_el.get_text(" ", strip=True).split()) if venue_el else None
        details = card.select_one("a.event-link[href]")
        own = card.select_one("a.event-title-link[href]")
        link = clean_url(absolutize_url(url, (details or own or {}).get("href") or url))
        ev = make_event(source, title=title, date_=start[:10],
                        time=_clock(start), end=_clock(end) if end else None,
                        url=link, location=_gcal_location(card) or venue, source_url=link, confidence="medium")
        if not ev:
            continue
        ev["community"] = venue or source["name"]
        ev["category"] = map_category(f"{cat} {title}", default_cat)
        # Curator provenance, on the key the curator dedupe passes read (named for
        # ig-parser, which was the only curator before this one; stripped from the
        # artifact like every underscore field). refresh.ig_curators lists
        # "curiousastoria" as a curator, so prefer_primary_over_curator drops a pick
        # the host lists itself at the same venue + date + minute under another name
        # ("Glycerin Soap Making" vs the studio's "Weekend Soap Making: Self-Guided").
        ev["_ig_source"] = "curiousastoria"
        events.append(ev)

    note = (f"{len(cards)} cards; {other} outside {sorted(wanted)} skipped"
            if wanted else f"{len(cards)} cards")
    if not events:
        return FetchResult(note="Curious Astoria: no upcoming picks (" + note + ")")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming {'/'.join(sorted(wanted)) or ''} picks listed",
        "where": url.split("/")[2],
        "source_url": url,
        "confidence": "high",
    })
