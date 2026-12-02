"""Regression check for the SpotHopper fetcher (scrapers/spothopper.py).
Run standalone (no pytest):  .venv/bin/python tests/test_spothopper.py

Offline: serves a saved SpotHopper payload (scripts/fixtures/spothopper/) so the
test never touches the network.

The thing this really guards is the DATE TRAP. SpotHopper's `event_date` is a
LOCAL calendar day stamped with a bogus midnight-UTC offset
("2026-08-21T00:00:00.000+00:00" for a show its own page prints as "Friday
August 21st"). Eastern-converting that string yields 2026-08-20 — every event a
day early. If someone "simplifies" `_date()` into `parse_date(item["event_date"])`
this test fails loudly.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import json

from scrapers import spothopper

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "spothopper",
                       "events.json")
PAGE = "https://sacsplace.com/entertainment"


class FakeHttp:
    """Serves the fixture payload for any spothopperapp API URL."""

    def __init__(self):
        self.urls = []

    def get_json(self, url):
        self.urls.append(url)
        with open(FIXTURE, encoding="utf-8") as fh:
            return json.load(fh)


SOURCE = {
    "name": "Sac's Place",
    "url": PAGE,
    "_community": "Sac's Place",
    "_category": "arts",
    "fetch": {"type": "spothopper", "spot_id": 6754, "url": PAGE},
}

failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
    if not cond:
        failures.append(name)


def main():
    http = FakeHttp()
    res = spothopper.fetch(SOURCE, http)
    by_title = {e["title"]: e for e in res.events}

    check("hits the spot's own API endpoint",
          http.urls == ["https://www.spothopperapp.com/api/spots/6754/events"],
          repr(http.urls))

    # --- the date trap -------------------------------------------------------
    mixerhead = by_title.get("Summer Concert Series - Mixerhead")
    check("published event exists", mixerhead is not None)
    if mixerhead:
        check("midnight-UTC event_date keeps its LOCAL day (not a day early)",
              mixerhead["date"] == "2026-08-21",
              f"got {mixerhead['date']!r}, the trap value is '2026-08-20'")
        # the site prints "Friday August 21st" — weekday math is the independent
        # check that we landed on the right calendar day, per CLAUDE.md.
        weekday = datetime.date(2026, 8, 21).strftime("%A")
        check("that date really is the weekday the venue page prints (Friday)",
              weekday == "Friday", weekday)
        check("start time comes from the local start_time field",
              mixerhead["time"] == "19:00", repr(mixerhead["time"]))
        # Deliberate: the linked spot's address is un-hyphenated ("3511 35th
        # Avenue") and doesn't geocode, and its lat/lng is stale. Emitting it
        # would block resolve_locations from stamping the curated `venue`, so the
        # fetcher must leave location empty.
        check("no location emitted, so the curated `venue` can fill it",
              mixerhead["location"] is None, repr(mixerhead["location"]))
        check("links to the venue's public events page",
              mixerhead["url"] == PAGE and mixerhead["source_url"] == PAGE)

    # --- publish gates -------------------------------------------------------
    check("unpublished draft is dropped", "Hidden Draft" not in by_title)
    check("recurrence template is dropped", "Series Template" not in by_title)

    allday = by_title.get("All Day Thing")
    check("all-day event kept but with no clock time",
          allday is not None and allday["time"] is None,
          repr(allday["time"]) if allday else "missing")

    check("only the publishable rows survive", len(res.events) == 4,
          f"got {len(res.events)}")
    check("last_activity points at the soonest event",
          res.last_activity and res.last_activity["date"] == "2026-08-21",
          repr(res.last_activity))

    # --- empty vs broken -----------------------------------------------------
    class EmptyHttp:
        def get_json(self, url):
            return {"events": [], "linked": {"spots": []}}

    empty = spothopper.fetch(SOURCE, EmptyHttp())
    check("empty payload yields a diagnostic note, not events",
          not empty.events and "returned=0" in (empty.note or ""),
          repr(empty.note))

    print()
    if failures:
        print(f"{len(failures)} FAILURE(S): {', '.join(failures)}")
        return 1
    print("all spothopper checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
