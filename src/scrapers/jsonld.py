"""JSON-LD fetcher: the workhorse for modern org sites. Fetches a page, pulls
every <script type="application/ld+json"> block, and harvests schema.org `Event`
objects (the structured-data format most event calendars, Shopify, Squarespace,
WordPress event plugins, and Meetup emit). Produces dated events + a
last_activity signal from the soonest upcoming one.

An optional `scope` block gates events geographically, for an organizer whose
listings span more than the neighborhood (an aggregator mirror, a group that also
books Manhattan rooms):

    "fetch": {"type": "jsonld", "url": "...",
              "scope": {"zips": ["11101", ...],        # match an address ZIP
                        "contains": ["dkpublic", ...]}} # or a venue/street fragment

`zips` mirrors the eventbrite fetcher's gate, but plenty of feeds omit the ZIP
entirely (AllEvents writes "38-40 29th Street,New York, New York"), so `contains`
covers those. An event passes if EITHER matches. **Fail-closed**, same rule as
eventbrite: no location, or one that matches nothing, is dropped — so a newly
booked venue is silently excluded until someone widens the scope, rather than
quietly publishing an out-of-neighborhood event. The dropped count goes in the
note so a /curate pass can see it happening. Omit `scope` and nothing is filtered.
"""
import html as htmllib
import json
import re

from bs4 import BeautifulSoup

from .normalize import FetchResult, make_event, parse_time

_ZIP_RE = re.compile(r"\b(\d{5})\b")


def _in_scope(location, scope):
    """Fail-closed: keep an event only if its location matches an allowed ZIP or
    a configured venue/street fragment."""
    if not location:
        return False
    zips = set(scope.get("zips") or ())
    if zips and zips.intersection(_ZIP_RE.findall(location)):
        return True
    loc = location.lower()
    return any(frag.lower() in loc for frag in (scope.get("contains") or ()))


def _iter_objects(node):
    """Yield every dict in a parsed JSON-LD blob, walking @graph and lists."""
    if isinstance(node, dict):
        if "@graph" in node and isinstance(node["@graph"], list):
            for item in node["@graph"]:
                yield from _iter_objects(item)
        yield node
    elif isinstance(node, list):
        for item in node:
            yield from _iter_objects(item)


def _is_event(obj):
    t = obj.get("@type")
    if isinstance(t, list):
        return any("Event" in str(x) for x in t)
    return "Event" in str(t or "")


def _location_str(loc):
    if isinstance(loc, str):
        return loc
    if isinstance(loc, list) and loc:
        return _location_str(loc[0])
    if isinstance(loc, dict):
        name = loc.get("name")
        addr = loc.get("address")
        if isinstance(addr, dict):
            addr = ", ".join(filter(None, [
                addr.get("streetAddress"), addr.get("addressLocality")]))
        return ", ".join(filter(None, [name, addr if isinstance(addr, str) else None]))
    return None


def harvest(html, source):
    """Extract normalized Event rows from a page's JSON-LD. Shared with meetup."""
    soup = BeautifulSoup(html, "lxml")
    events = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text() or ""
        try:
            blob = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for obj in _iter_objects(blob):
            if not _is_event(obj):
                continue
            url = obj.get("url")
            if isinstance(url, dict):
                url = url.get("@id") or url.get("url")
            ev = make_event(
                source,
                # some builders (Webflow) HTML-escape inside the JSON: "&amp;" → "&"
                title=htmllib.unescape(obj.get("name") or "") or None,
                date_=obj.get("startDate"),
                time=parse_time(obj.get("startDate")),
                end=parse_time(obj.get("endDate")),
                url=url,
                location=_location_str(obj.get("location")),
                source_url=source["fetch"].get("url"),
                confidence="high",
            )
            if ev:
                events.append(ev)
    return events


def fetch(source, http):
    url = source["fetch"]["url"]
    html = http.get_text(url)
    events = harvest(html, source)
    if not events:
        from bs4 import BeautifulSoup
        n_ld = len(BeautifulSoup(html, "lxml").find_all(
            "script", attrs={"type": "application/ld+json"}))
        return FetchResult(note=f"no schema.org Event data ({n_ld} JSON-LD blocks "
                           "on page, none of type Event — likely JS-rendered)")

    scope = source["fetch"].get("scope")
    dropped = 0
    if scope:
        kept = [e for e in events if _in_scope(e.get("location"), scope)]
        dropped = len(events) - len(kept)
        events = kept
        if not events:
            return FetchResult(note=f"all {dropped} event(s) fell outside the "
                               "configured scope (no allowed ZIP or venue fragment "
                               "in their addresses)")

    # freshness signal from the soonest event
    soonest = min(events, key=lambda e: e["date"])
    last_activity = {
        "date": soonest["date"],
        "summary": "Upcoming: " + soonest["title"][:120],
        "where": url.split("/")[2],
        "source_url": url,
        "confidence": "high",
    }
    note = (f"scope gate dropped {dropped} out-of-neighborhood event(s)"
            if dropped else None)
    return FetchResult(events=events, last_activity=last_activity, note=note)
