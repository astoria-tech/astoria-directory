"""Fill data/<env>/venues.json with coordinates for event locations that lack them.

Reads a deployed communities.json (path as the positional arg, or the resolved
COMMUNITIES), collects distinct event `location` strings, geocodes the ones not
already cached via scrapers.geocode, and writes them back to the tracked
venues.json cache. Only cache-misses hit the network, so this is cheap to re-run.

    make geocode ENV=dev             # geocode only un-cached locations (cheap)
    make geocode ENV=dev FORCE=1     # re-geocode EVERY location (e.g. after
                                     # switching backend to Google), except any
                                     # entry marked "verified": true (hand-fixed).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scrapers.geocode import geocode
from scrapers.paths import COMMUNITIES, VENUES


def location_key(loc):
    return " ".join((loc or "").split()).strip()


def main():
    args = [a for a in sys.argv[1:] if a != "--force"]
    force = "--force" in sys.argv[1:]
    communities = args[0] if args else COMMUNITIES
    cache = json.load(open(VENUES, encoding="utf-8")) if os.path.exists(VENUES) else {}
    try:
        events = json.load(open(communities, encoding="utf-8")).get("events", [])
    except FileNotFoundError:
        sys.exit(f"no {communities} — deploy that env first (make deploy ENV=<env>)")

    locations = sorted({location_key(e["location"]) for e in events if e.get("location")})
    # --force re-geocodes every location, but never clobbers a hand-verified pin.
    todo = [loc for loc in locations
            if (force and not cache.get(loc, {}).get("verified")) or loc not in cache]
    print(f"{len(locations)} distinct locations · {len(cache)} cached · "
          f"{len(todo)} to geocode{' (FORCE)' if force else ''}")

    added = changed = 0
    for loc in todo:
        hit = geocode(loc)
        if hit:
            prev = cache.get(loc)
            cache[loc] = {**hit, "name": loc, "verified": False}
            if not prev:
                added += 1
            elif (prev.get("lat"), prev.get("lng")) != (hit["lat"], hit["lng"]):
                changed += 1
                print(f"  ~ {loc}  {prev.get('lat')},{prev.get('lng')} [{prev.get('source')}]"
                      f"  ->  {hit['lat']},{hit['lng']} [{hit['source']}]")
                continue
            print(f"  ✓ {loc}  ->  {hit['lat']}, {hit['lng']}  [{hit['source']}]")
        elif force and loc in cache and not cache[loc].get("verified"):
            del cache[loc]          # was a stale/centroid guess — drop it, don't keep a wrong pin
            print(f"  ✗ {loc}  — dropped (no confident result; add by hand + set verified:true)")
        else:
            print(f"  ✗ {loc}  — no in-bbox result (add/fix by hand in venues.json)")

    json.dump(dict(sorted(cache.items())), open(VENUES, "w", encoding="utf-8"),
              indent=2, ensure_ascii=False)
    print(f"wrote {VENUES}  (+{added} new, ~{changed} moved, {len(cache)} total)")


if __name__ == "__main__":
    main()
