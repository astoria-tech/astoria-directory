"""Geocoder for Astoria venues — pluggable backend + bbox sanity check.

Turns an event `location` string into {lat, lng}. Used ONLY by the `make geocode`
tooling step, which caches results into `data/<env>/venues.json`; refresh.py then
does a pure dict lookup (no network) to stamp events. Backends:

  - `nominatim` (default, free): OpenStreetMap; polite 1 req/s + descriptive UA.
  - `google` (set GEOCODER=google + GOOGLE_GEOCODING_KEY): paid, robust — the
    "pay only for cache-misses" path for venues Nominatim can't place.

Queries are biased to Astoria and results outside the Astoria bounding box are
rejected, so a bad match leaves the venue un-pinned (fix by hand) rather than
dropping a pin in the wrong place.
"""
import os
import re
import time

import requests

from .http import USER_AGENT

# Astoria bounding box: Queensboro Plaza (SW) up to the Con Ed Astoria plant (NE),
# padded a little. Used to bias the query AND to reject out-of-area matches.
#
# `west` was -73.955, which cut off the western LIC waterfront: Hunter's Point
# South Park's entrance (Center Blvd & Borden Ave) sits at ~-73.961, so all four
# spellings of that venue were rejected by this guard and its whole "Kids In
# Motion" series published unpinned — a parse that worked, thrown away at the last
# step. -73.965 reaches the Center Blvd shoreline (and Gantry Plaza) while staying
# east of the East River channel at these latitudes.
#
# `east` was -73.895, which cut off the eastern edge of Astoria itself: Bowl 360
# (19-45 49th St, 11105) geocodes ROOFTOP to -73.8947 and was rejected on every
# spelling (2026-11-28), and Astoria Heights runs to about -73.887. -73.885 takes
# in all of 11105 while stopping short of East Elmhurst and LaGuardia (~-73.88).
BBOX = {"south": 40.735, "west": -73.965, "north": 40.795, "east": -73.885}

# Sub-locations that belong to a larger geocodable place — a bare "Astoria Pool"
# or "…North Lawn" isn't its own POI, but it sits inside Astoria Park. If the
# direct queries miss and the location mentions one of these, fall back to the
# parent's coordinates (accurate — the event really is in that park/square).
ANCHORS = {
    "astoria park": "Astoria Park, Queens, NY",
    "astoria pool": "Astoria Park, Queens, NY",
    "athens square": "Athens Square Park, Astoria, Queens, NY",
    "rainey park": "Rainey Park, Queens, NY",
}


def _in_bbox(lat, lng):
    return (BBOX["south"] <= lat <= BBOX["north"]
            and BBOX["west"] <= lng <= BBOX["east"])


def _nominatim(query):
    # viewbox biases results toward Astoria but is NOT a hard bound (bounded=0) —
    # Nominatim's POI/hyphenated-Queens-address matching is weak under a hard
    # bound. The caller's _in_bbox check still rejects any out-of-area match.
    resp = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1,
                "viewbox": f"{BBOX['west']},{BBOX['north']},{BBOX['east']},{BBOX['south']}"},
        headers={"User-Agent": USER_AGENT}, timeout=15)
    resp.raise_for_status()
    time.sleep(1.1)  # OSM usage policy: <= 1 request/second
    data = resp.json()
    return (float(data[0]["lat"]), float(data[0]["lon"])) if data else None


# Google result `types` that mean "a region, not a place" — when Google can't
# resolve a name it falls back to the neighborhood/locality CENTROID (e.g. any
# unknown "Halsey's" -> the middle of Astoria). Reject those: a wrong pin on the
# neighborhood centroid is worse than leaving the venue un-pinned.
_GOOGLE_REGION = {
    "neighborhood", "locality", "sublocality", "sublocality_level_1",
    "administrative_area_level_1", "administrative_area_level_2",
    "administrative_area_level_3", "postal_code", "country",
}


# A `route` result is a whole street, pinned at its geometric midpoint: "37th Ave"
# lands near 31st St even when the event is at 69th-89th St in Jackson Heights,
# and "31st St, Ditmars to 21st Ave" lands a mile south of Ditmars. Same failure
# as the neighborhood centroid, one level down — treat it as a miss.
_GOOGLE_STREET = {"route"}

# Result types that ARE a specific address or corner. On these, Google's
# `partial_match` means it swapped in a different address it liked better:
# "10-28 46th Avenue, Astoria" came back as 37-10 28th St (Fifth Hammer Brewing
# pinned 1.2 miles off), "56-21 2nd St" as 23-56 21st St, "37 St btw 34 & 35
# Aves" as 35th Ave & 34th St. A partial match on a business NAME is usually fine
# ("31st Ave Open Streets" -> a real spot on 31st Ave), so this only bites on
# address-shaped results.
_GOOGLE_ADDRESS = {"street_address", "premise", "subpremise", "intersection"}

_HOUSE_NUMBER = re.compile(r"\b\d+-\d+\b")


def _google_pick(top, query):
    """Decide whether Google's top result is a pin we trust. Returns (lat, lng) or
    None. Pure, so the rules are testable offline."""
    types = set(top.get("types", []))
    if types & (_GOOGLE_REGION | _GOOGLE_STREET):    # a centroid, not a place
        return None
    if top.get("partial_match") and types & _GOOGLE_ADDRESS:
        # Keep it only if Google kept our Queens house number (it often flags
        # partial_match for dropping "Astoria" alone: 40-20 Broadway is right).
        nums = _HOUSE_NUMBER.findall(query)
        if not nums or not any(n in top.get("formatted_address", "") for n in nums):
            return None
    loc = top["geometry"]["location"]
    return (loc["lat"], loc["lng"])


def _google(query, key):
    resp = requests.get(
        "https://maps.googleapis.com/maps/api/geocode/json",
        params={"address": query, "key": key,
                "bounds": f"{BBOX['south']},{BBOX['west']}|{BBOX['north']},{BBOX['east']}"},
        timeout=15)
    resp.raise_for_status()
    results = resp.json().get("results") or []
    return _google_pick(results[0], query) if results else None


_STREET = (r"\d[\w-]*\s+[\w.]+(?:\s+\w+)*?\s+"
           r"(?:St|Ave|Blvd|Rd|Dr|Pl|Street|Avenue|Boulevard|Road|Drive|Place)\b\.?")


def _with_neighborhood_context(text):
    text = text.strip().strip(",").strip()
    low = text.lower()
    return text if ("astoria" in low or "queens" in low) else f"{text}, Astoria, Queens, NY"


def _query_variants(location):
    """Ordered query variants for one location string — a bare address geocodes far
    more reliably than 'Venue Name, 32-01 Vernon Blvd', and a plain venue name beats
    a name with a sub-descriptor like '(in Astoria Park)'."""
    loc = " ".join((location or "").split())
    if not loc:
        return []
    base = loc.split("(")[0]                 # drop "(in Astoria Park)" etc.
    name = base.split(",")[0]                # venue name before the first comma
    out = []
    m = re.search(_STREET, base)
    if m:
        out.append(_with_neighborhood_context(m.group(0)))    # 1) the street address alone
    out.append(_with_neighborhood_context(name))              # 2) venue name + neighborhood
    if base.strip() != name.strip():
        out.append(_with_neighborhood_context(base))          # 3) name + address as given
    # 4) LAST resort: the parenthetical's own content. Usually a sub-descriptor
    # worth dropping ("(backyard)", "(18+)") — but NYC Parks writes its locations
    # as "Entrance - <cross streets> (in <Park>)", where the park is the ONLY
    # geocodable part and everything before it is a bare intersection. Dropping it
    # left Hunter's Point South Park's whole "Kids In Motion" series querying
    # "Entrance - Center Boulevard and Borden Avenue, Astoria, Queens, NY" — the
    # wrong neighborhood and no venue — so it never pinned. Tried after the
    # variants above, so a real name/address still wins, and still bbox-gated.
    inner = re.search(r"\(([^)]*)\)", loc)
    if inner:
        sub = re.sub(r"^(?:in|at)\s+", "", inner.group(1).strip(), flags=re.I)
        if sub:
            out.append(_with_neighborhood_context(sub))
    seen, uniq = set(), []
    for q in out:
        if q not in seen:
            seen.add(q)
            uniq.append(q)
    return uniq


def geocode(location):
    """Geocode a venue/location string. Returns {'lat','lng','source'} or None.
    Tries a few query variants; the first in-bbox hit wins."""
    backend = os.environ.get("GEOCODER", "nominatim").lower()
    key = os.environ.get("GOOGLE_GEOCODING_KEY")
    queries = _query_variants(location)
    low = (location or "").lower()
    for key_kw, parent in ANCHORS.items():        # parent fallback goes last
        if key_kw in low and parent not in queries:
            queries.append(parent)
    for query in queries:
        try:
            if backend == "google" and key:
                hit, source = _google(query, key), "google"
            else:
                hit, source = _nominatim(query), "nominatim"
        except Exception:  # noqa: BLE001 — network/parse hiccup → treat as miss
            continue
        if hit and _in_bbox(*hit):
            return {"lat": round(hit[0], 6), "lng": round(hit[1], 6), "source": source}
    return None
