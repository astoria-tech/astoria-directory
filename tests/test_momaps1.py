"""Regression check for the MoMA PS1 fetcher (scrapers/momaps1.py).
Run standalone (no pytest):  .venv/bin/python tests/test_momaps1.py

Offline: serves pages saved from momaps1.org on 2026-11-28 (trimmed of CSS and
images) from tests/fixtures/momaps1/, so the test never touches the network.

What it guards:
  * the TWELVE-HOUR TRAP: School Nite's machine stamp says 07:00, its display
    text says "7–11 p.m." — the event is at 19:00. Reading the time off the
    stamp publishes a 7 a.m. music night.
  * the year comes from the stamp ("Feb 18, 7–11 p.m." has none).
  * "12:00 a.m." means date-only, not midnight.
  * the day-of-month is not read as an hour ("January 11, 2027 at 7:00 p.m.").
  * exhibitions (/en/programs/) are never followed; past events are dropped;
    an event elsewhere than PS1 is dropped.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from scrapers import momaps1
from scrapers.normalize import clock_range

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "momaps1")
BASE = "https://www.momaps1.org"
UPCOMING = BASE + "/en/programs?timeframe=upcoming"
CALENDAR = BASE + "/en/calendar"

PAGES = {
    UPCOMING: "programs_upcoming.html",
    CALENDAR: "calendar.html",
    BASE + "/en/events/885-winter-talks-quinn-slobodian": "event_885.html",
    BASE + "/en/events/886-winter-talks-laleh-khalili": "event_886.html",
    BASE + "/en/events/887-workshop": "event_887.html",
    BASE + "/en/events/890-school-nite": "event_890.html",
    BASE + "/en/events/891-school-nite": "event_891.html",
    BASE + "/en/events/892-school-nite": "event_892.html",
    BASE + "/en/events/559-2025-annual-gala": "event_559.html",
}

SOURCE = {
    "name": "MoMA PS1",
    "url": CALENDAR,
    "_community": "MoMA PS1",
    "_category": "arts",
    "fetch": {"type": "momaps1", "url": UPCOMING, "urls": [CALENDAR]},
}

failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
    if not cond:
        failures.append(name)


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


class FakeHttp:
    """Serves fixtures by URL; anything else 403s like an unpublished page."""

    def __init__(self):
        self.urls = []

    def get_text(self, url, accept=None, attempts=3):
        self.urls.append(url)
        if url not in PAGES:
            raise OSError(f"403 {url}")
        return read(PAGES[url])


def parse(name, slug):
    return momaps1.parse_event(read(name), f"{BASE}/en/events/{slug}", SOURCE)


def main():
    # --- clock_range: the shared date-line clock parser ---
    check("range inherits pm", clock_range("Feb 18, 7–11 p.m.")[:2] == ("19:00", "23:00"))
    check("day-of-month is not an hour",
          clock_range("January 11, 2027 at 7:00 p.m.")[:2] == ("19:00", None))
    check("year is not an hour",
          clock_range("Thu, Dec 10, 2026, 6:30–8pm") == ("18:30", "20:00", "Thu, Dec 10, 2026"))
    check("11–1 p.m. starts in the morning", clock_range("11–1 p.m.")[:2] == ("11:00", "13:00"))
    check("first of a session list wins",
          clock_range("November 7, 2026 10 a.m. 11 a.m. 12 p.m.")[0] == "10:00")
    check("no meridiem, no time", clock_range("October 22")[:2] == (None, None))

    # --- single pages ---
    ev, _ = parse("event_890.html", "890-school-nite")
    check("School Nite at 19:00, not the stamp's 07:00",
          ev and (ev["date"], ev["time"], ev.get("end")) == ("2027-02-18", "19:00", "23:00"),
          str(ev and (ev["date"], ev["time"], ev.get("end"))))

    ev, _ = parse("event_883.html", "883-school-nite")
    check("hidden heading takes the lineup from og:title",
          ev and ev["title"] == "School Nite: Nourished by Time and Tromac",
          str(ev and ev["title"]))

    ev, _ = parse("event_887.html", "887-workshop")
    check("generic heading gets its subtitle",
          ev and ev["title"] == "Workshop: Family Artmaking" and ev["time"] == "10:30",
          str(ev and (ev["title"], ev["time"])))

    ev, _ = parse("event_885.html", "885-winter-talks-quinn-slobodian")
    check("long heading keeps the credit subtitle off",
          ev and ev["title"] == "Winter Talks: Quinn Slobodian"
          and (ev["date"], ev["time"]) == ("2027-01-11", "19:00"),
          str(ev and (ev["title"], ev["date"], ev["time"])))
    check("event links to its own page, no scraped location",
          ev and ev["url"].endswith("/en/events/885-winter-talks-quinn-slobodian")
          and ev["location"] is None)

    ev, _ = parse("event_925.html", "925-la-promesa-activation")
    check("12:00 a.m. is date-only", ev and ev["date"] == "2026-11-15" and ev["time"] is None,
          str(ev and (ev["date"], ev["time"])))

    ev, _ = parse("event_882.html", "882-looking-out-looking-in")
    check("session list -> first time, end from the stamp",
          ev and (ev["time"], ev.get("end")) == ("10:00", "15:00"),
          str(ev and (ev["time"], ev.get("end"))))

    ev, _ = parse("event_845.html", "845-halloween-family-day")
    check("dated event with a PS1 location is kept", ev and ev["date"] == "2026-10-17")
    moved = read("event_845.html").replace(
        "MoMA PS1</p>", "The Museum of Modern Art</p>", 1).replace(
        "22-25 Jackson Avenue", "11 West 53 Street, New York, NY 10019")
    ev, why = momaps1.parse_event(moved, BASE + "/en/events/845", SOURCE)
    check("event elsewhere than PS1 is dropped", ev is None and why == "offsite", str(why))

    # --- the whole fetch, pinned to the capture day ---
    real_dt = momaps1.datetime.datetime

    class Frozen(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2026, 11, 28, 12, 0, tzinfo=tz)

    momaps1.datetime.datetime = Frozen
    try:
        http = FakeHttp()
        res = momaps1.fetch(SOURCE, http)
    finally:
        momaps1.datetime.datetime = real_dt
    got = [(e["date"], e["time"], e["title"]) for e in res.events]
    for row in got:
        print("      ", row)
    check("upcoming events found", len(res.events) == 6, f"{len(res.events)} events")
    check("exhibition pages never fetched",
          not any("/en/programs/" in u for u in http.urls))
    check("calendar ?day= views never fetched", not any("day=" in u for u in http.urls))
    check("past nav gala dropped, not published",
          not any("Gala" in t for _, _, t in got))
    check("three School Nites at 19:00",
          sum(1 for d, t, ti in got if ti == "School Nite" and t == "19:00") == 3)
    check("last_activity is the soonest event",
          res.last_activity and res.last_activity["date"] == "2027-01-11")

    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all passed")


if __name__ == "__main__":
    main()
