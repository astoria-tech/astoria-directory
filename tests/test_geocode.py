"""Regression check for the geocoder's query-variant builder (scrapers/geocode.py).
Run standalone (no pytest):  .venv/bin/python tests/test_geocode.py

Pure/offline — `_query_variants` builds query strings and `_google_pick` judges a
canned Google result; neither touches the network.

The case that matters: NYC Parks writes a location as
"Entrance - <cross streets> (in <Park Name>)". `_query_variants` drops the
parenthetical as a sub-descriptor, which is right for "(backyard)" or "(18+)" but
threw away the ONLY geocodable part here — so Hunter's Point South Park's whole
"Kids In Motion" series queried "Entrance - Center Boulevard and Borden Avenue,
Astoria, Queens, NY" (wrong neighborhood, no venue) and published unpinned.
The parenthetical is now a LAST-resort variant, so a real name/address still wins.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.geocode import BBOX, _google_pick, _in_bbox, _query_variants

PARKS = "Entrance - Center Boulevard and Borden Avenue (in Hunter's Point South Park)"


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def main():
    failed = 0

    # --- the NYC Parks "(in <Park>)" shape ---
    c = _query_variants(PARKS)
    failed += check("the park inside the parens becomes a candidate",
                    any("Hunter's Point South Park" in q for q in c))
    failed += check("the leading 'in ' is stripped, not queried literally",
                    not any("in Hunter's Point" in q for q in c))
    failed += check("the bare intersection is still tried FIRST (a real address wins)",
                    c[0].startswith("Entrance - Center Boulevard"))
    failed += check("the park variant is last, so it only fires when the rest miss",
                    "Hunter's Point South Park" in c[-1])

    # --- the parenthetical is still treated as noise where it should be ---
    c = _query_variants("The Bonnie (backyard)")
    failed += check("a sub-descriptor still yields the venue name first",
                    c[0].startswith("The Bonnie,"))

    # --- pre-existing behaviour is unchanged (purely additive) ---
    c = _query_variants("Socrates Sculpture Park, 32-01 Vernon Blvd")
    failed += check("street address still leads for a name+address string",
                    c[0].startswith("32-01 Vernon Blvd"))
    failed += check("no parens -> no extra variant", len(c) == 3)
    failed += check("empty location -> no queries", _query_variants("") == [])

    # --- the bbox reaches the western LIC waterfront but not Manhattan ---
    failed += check("Hunter's Point South Park is inside the bbox",
                    _in_bbox(40.742294, -73.960683))
    failed += check("the Con Ed / Astoria side is still inside", _in_bbox(40.78, -73.90))
    failed += check("the bbox stops short of the East River channel",
                    BBOX["west"] == -73.965 and not _in_bbox(40.75, -73.98))
    failed += check("bbox reaches eastern Astoria (Bowl 360, Astoria Heights), not LaGuardia",
                    _in_bbox(40.773136, -73.8947354) and _in_bbox(40.768, -73.887)
                    and not _in_bbox(40.770, -73.875))

    # --- _google_pick: which Google results are trusted (real responses, 2026-10-04) ---
    def res(addr, types, partial=False, lat=40.75, lng=-73.93):
        r = {"formatted_address": addr, "types": types,
             "geometry": {"location": {"lat": lat, "lng": lng}}}
        if partial:
            r["partial_match"] = True
        return r

    failed += check("a street midpoint ('37th Ave' route) is a miss",
                    _google_pick(res("37th Ave, Queens, NY, USA", ["route"]),
                                 "37th Ave, Astoria, Queens, NY") is None)
    failed += check("a swapped address (10-28 46th Ave -> 37-10 28th St) is a miss",
                    _google_pick(res("37-10 28th St, Long Island City, NY 11101, USA",
                                     ["premise", "street_address"], partial=True),
                                 "10-28 46th Avenue, Astoria, Queens, NY") is None)
    failed += check("a swapped intersection is a miss",
                    _google_pick(res("35th Ave & 34th St, Queens, NY 11106, USA",
                                     ["intersection"], partial=True),
                                 "37 St btw 34 & 35 Aves, Astoria, Queens, NY") is None)
    failed += check("a partial match that kept our house number is trusted",
                    _google_pick(res("40-20 Broadway, Astoria, NY 11103, USA",
                                     ["premise", "street_address"], partial=True),
                                 "40-20 Broadway, Astoria, Queens, NY") == (40.75, -73.93))
    failed += check("a partial match on a business name is trusted",
                    _google_pick(res("34-02 31st Avenue, Astoria, NY 11106, USA",
                                     ["establishment", "point_of_interest"], partial=True),
                                 "31st Ave Open Streets, Astoria, Queens, NY") is not None)
    failed += check("an exact address is trusted",
                    _google_pick(res("10-28 46th Ave, Long Island City, NY 11101, USA",
                                     ["premise", "street_address"]),
                                 "10-28 46th Ave, Astoria, Queens, NY") is not None)
    failed += check("the neighborhood centroid is still a miss",
                    _google_pick(res("Astoria, Queens, NY, USA", ["neighborhood", "political"]),
                                 "Halsey's, Astoria, Queens, NY") is None)

    print("\n" + ("all geocode tests passed" if not failed else f"{failed} FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
