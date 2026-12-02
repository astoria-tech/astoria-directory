"""Regression check for the ig-events fetcher's out-of-neighborhood gates.
Run standalone (no pytest):  .venv/bin/python tests/test_igevents.py

Offline: a FakeHttp serves an inline ig-parser payload. Guards `exclude` (location
fragments) and `exclude_cities` (whole-match on ig-parser's `city`), added after
@astoriachess re-posted four Manhattan events that reached the calendar.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import igevents

ITEMS = [
    {"title": "Astoria Chess Club", "dateTime": "2099-10-07T18:00:00-04:00", "source": "@astoriachess",
     "location": {"name": "Bohemian Hall", "address": "29-19 24th Ave", "city": "Astoria"}},
    {"title": "Jazz WaHi Weekly Jam", "dateTime": "2099-10-06T20:00:00-04:00", "source": "@astoriachess",
     "location": {"name": "Kismat", "address": "603 Fort Washington Ave", "city": "New York"}},
    {"title": "Herald Square Concert", "dateTime": "2099-10-08T12:00:00-04:00", "source": "@amc",
     "location": {"name": "Herald Square", "city": "Astoria"}},
    {"title": "Halloweenie Costume Contest", "dateTime": "2099-10-25T12:00:00-04:00",
     "source": "@longdogsofastoria", "location": None},
    {"title": "Sunnyside Market", "dateTime": "2099-10-09T12:00:00-04:00", "source": "@weheartastoria",
     "location": {"name": "Bliss Plaza", "city": "Sunnyside"}},
]


class FakeHttp:
    def get_json(self, url):
        return ITEMS


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def main():
    failed = 0
    base = {"name": "Astoria Instagram Events", "url": "https://www.instagram.com/",
            "fetch": {"type": "ig-events"}}
    plain = igevents.fetch(base, FakeHttp())
    failed += check("no gates: everything publishes", len(plain.events) == 5 and plain.note is None)

    src = {**base, "fetch": {"type": "ig-events", "exclude": ["herald square"],
                             "exclude_cities": ["New York"]}}
    res = igevents.fetch(src, FakeHttp())
    titles = {e["title"] for e in res.events}
    failed += check("exclude_cities drops a Manhattan ('New York') venue",
                    "Jazz WaHi Weekly Jam" not in titles)
    failed += check("exclude still drops a named location fragment",
                    "Herald Square Concert" not in titles)
    failed += check("Astoria, Sunnyside and city-less events are kept (fail-open)",
                    titles == {"Astoria Chess Club", "Halloweenie Costume Contest",
                               "Sunnyside Market"})
    failed += check("both drops counted in the note", "dropped 2" in (res.note or ""))
    failed += check("community is the host venue, not the handle",
                    any(e["community"] == "Bohemian Hall" for e in res.events))

    print()
    if failed:
        print(f"{failed} check(s) FAILED")
        sys.exit(1)
    print("all igevents checks passed")


if __name__ == "__main__":
    main()
