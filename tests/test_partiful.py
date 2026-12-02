"""Regression check for the Partiful host-profile fetcher (scrapers/partiful.py).
Run standalone (no pytest):  .venv/bin/python tests/test_partiful.py

Offline: tests/fixtures/partiful/ holds trimmed copies of Malikah's real profile
and four of its event pages (only the __NEXT_DATA__ fields the fetcher reads).
The four cover every location shape Partiful serves:
  - Pilates (Oct 23)        freeform address with a ZIP          -> kept, pinned
  - Membership mtg (Oct 25) address hidden until RSVP, "Astoria"  -> kept, no location
  - Cozy Night-In (Oct 16)  structured name + addressLines        -> kept when upcoming
  - Met trip (Jan 10)       hidden, approximate "New York, NY"    -> dropped (out of area)
"""
import datetime
import os
import sys
import zoneinfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import partiful

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "partiful")
PROFILE = "https://partiful.com/u/SMjUHT8ojRtMWUy0gp3d"
ET = zoneinfo.ZoneInfo("America/New_York")
SOURCE = {"name": "Malikah", "url": "https://www.malikah.org/events",
          "fetch": {"type": "partiful", "url": PROFILE}}


class FakeHttp:
    def __init__(self):
        self.fetched = []

    def get_text(self, url, accept=None, attempts=3):
        self.fetched.append(url)
        name = "profile.html" if "/u/" in url else f"event_{url.rsplit('/', 1)[1]}.html"
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            return fh.read()


failures = 0


def check(label, cond):
    global failures
    print(("  ok  " if cond else "  FAIL") + " " + label)
    if not cond:
        failures += 1


# --- 1. a normal run on 2026-10-22: two upcoming, both in Astoria
http = FakeHttp()
r = partiful.fetch(SOURCE, http, now=datetime.datetime(2026, 10, 22, 18, 0, tzinfo=ET))
by = {e["title"]: e for e in r.events}
check("two upcoming events kept", len(r.events) == 2)
check("past events are not fetched (profile + 2 detail pages only)", len(http.fetched) == 3)
p = by.get("Pilates Class for Women", {})
check("UTC 22:30Z becomes 6:30 PM local on the same day",
      p.get("date") == "2026-10-23" and p.get("time") == "18:30")
check("freeform address is the location", p.get("location") == "25-61 Steinway St, Queens, NY 11103")
check("links to the event's own page", p.get("url") == "https://partiful.com/e/BpVdCzfR8xgkXwrwXGTM")
m = by.get("Malikah Monthly Membership Meeting!", {})
check("hidden-address Astoria event kept WITHOUT a location", m and not m.get("location"))
check("end time converted too", m.get("time") == "17:00" and m.get("end") == "19:00")
check("last_activity points at the soonest", r.last_activity and r.last_activity["date"] == "2026-10-23")

# --- 2. a run back in January: the Met trip is upcoming and must be dropped
r = partiful.fetch(SOURCE, FakeHttp(), now=datetime.datetime(2026, 1, 1, tzinfo=ET))
titles = {e["title"] for e in r.events}
check("out-of-area hidden-address event dropped",
      "Egyptians+ at the MET: Free Group Trip!" not in titles)
check("dropped count reported in the note", r.note and "1 out-of-area" in r.note)
cozy = next((e for e in r.events if e["title"] == "Girls Cozy Night-In"), {})
check("structured address = name + addressLines",
      cozy.get("location") == "Malikah, 25-61 Steinway St, Astoria, NY 11103")

# --- 3. the gate on its own
check("ZIP outside the set is dropped", not partiful.keep("1000 5th Ave, New York, NY 10028", "", partiful.NEIGHBORHOOD_ZIPS, partiful.NEIGHBORHOODS))
check("address without a ZIP fails closed", not partiful.keep("25-61 Steinway St", "Astoria", partiful.NEIGHBORHOOD_ZIPS, partiful.NEIGHBORHOODS))
check("no address and no neighborhood fails closed", not partiful.keep(None, "", partiful.NEIGHBORHOOD_ZIPS, partiful.NEIGHBORHOODS))

# --- 4. nothing upcoming is a clean empty, not an error
r = partiful.fetch(SOURCE, FakeHttp(), now=datetime.datetime(2027, 1, 1, tzinfo=ET))
check("all-past profile -> empty with a note", not r.events and "all past" in (r.note or ""))

print()
if failures:
    print(f"{failures} partiful test(s) FAILED")
    sys.exit(1)
print("all partiful tests passed")
