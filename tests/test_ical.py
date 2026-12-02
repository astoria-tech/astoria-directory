"""Regression check for the generic iCal fetcher (scrapers/ical.py).
Run standalone (no pytest):  .venv/bin/python tests/test_ical.py

Offline: the http client is a stub that serves an inline .ics.

What it guards is `exclude_titles`. Astoria Center of Israel's Tribe feed lists
its enrolled Hebrew School classes beside the services and programs open to
anyone (2026-11-14); the class sessions aren't something a visitor can attend.
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import ical

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:1
DTSTART;TZID=America/New_York:20991117T153000
SUMMARY:Hebrew School
LOCATION:27-35 Crescent Street
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;TZID=America/New_York:20991121T100000
SUMMARY:Shabbat Services
LOCATION:ACI Sanctuary
URL:https://astoriacenter.org/event/shabbat-services/
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTART;TZID=America/New_York:20991205T153000
SUMMARY:HEBREW SCHOOL + Menorah Lighting
END:VEVENT
END:VCALENDAR
"""

ONLY_EXCLUDED = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:1
DTSTART;TZID=America/New_York:20991117T153000
SUMMARY:Hebrew School
END:VEVENT
END:VCALENDAR
"""


# A weekly class anchored in the past, still running: one EXDATE, one session moved
# and retitled via RECURRENCE-ID, one extra RDATE session, and a series that ENDED
# (UNTIL in the past) which must contribute nothing.
RECURRING = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VTIMEZONE
TZID:America/New_York
BEGIN:STANDARD
DTSTART:19701101T020000
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU
TZOFFSETFROM:-0400
TZOFFSETTO:-0500
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:19700308T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU
TZOFFSETFROM:-0500
TZOFFSETTO:-0400
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:salsa
DTSTART;TZID=America/New_York:20260106T190000
DTEND;TZID=America/New_York:20260106T200000
RRULE:FREQ=WEEKLY;BYDAY=TU
EXDATE;TZID=America/New_York:20261215T190000
RDATE;TZID=America/New_York:20261218T190000
SUMMARY:Salsa Class
LOCATION:Studio A
END:VEVENT
BEGIN:VEVENT
UID:salsa
RECURRENCE-ID;TZID=America/New_York:20261208T190000
DTSTART;TZID=America/New_York:20261209T193000
SUMMARY:Salsa Class (moved)
LOCATION:Studio B
END:VEVENT
BEGIN:VEVENT
UID:old
DTSTART;TZID=America/New_York:20250101T100000
RRULE:FREQ=WEEKLY;UNTIL=20250301T000000Z
SUMMARY:Ended Series
END:VEVENT
BEGIN:VEVENT
UID:utc
DTSTART:20261203T000000Z
SUMMARY:UTC One-off
END:VEVENT
END:VCALENDAR
"""


class StubHttp:
    def __init__(self, text):
        self.text = text

    def get_text(self, url, accept=None):
        return self.text


def check(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    return 0 if ok else 1


def run(text, cfg, today=None):
    src = {"name": "Astoria Center of Israel", "url": "https://astoriacenter.org/",
           "fetch": {"type": "ical", "url": "https://astoriacenter.org/?ical=1", **cfg}}
    return ical.fetch(src, StubHttp(text), today=today)


def main():
    failed = 0

    res = run(ICS, {})
    failed += check("without exclude_titles every VEVENT is kept",
                    len(res.events) == 3 and res.note is None)

    t = {e["title"]: e for e in res.events}
    failed += check("time, location and URL come through",
                    t["Shabbat Services"]["time"] == "10:00"
                    and t["Shabbat Services"]["location"] == "ACI Sanctuary"
                    and t["Shabbat Services"]["url"] == "https://astoriacenter.org/event/shabbat-services/")

    res = run(ICS, {"exclude_titles": ["hebrew school"]})
    failed += check("exclude_titles drops matching SUMMARYs (case-insensitive) and notes it",
                    [e["title"] for e in res.events] == ["Shabbat Services"]
                    and "exclude_titles dropped 2" in (res.note or ""))

    res = run(ONLY_EXCLUDED, {"exclude_titles": ["hebrew school"]})
    failed += check("a feed emptied by exclude_titles says so in its note",
                    not res.events and "exclude_titles dropped 1" in (res.note or ""))

    # --- recurrence expansion ---
    res = run(RECURRING, {"expand_weeks": 3}, today=date(2026, 12, 1))
    got = sorted((e["date"], e["time"], e["title"]) for e in res.events)
    failed += check("weekly RRULE expands into the window, EXDATE dropped, RDATE added, "
                    "RECURRENCE-ID override applied, ended series ignored",
                    got == [
                        ("2026-12-01", "19:00", "Salsa Class"),
                        ("2026-12-02", "19:00", "UTC One-off"),
                        ("2026-12-09", "19:30", "Salsa Class (moved)"),
                        ("2026-12-18", "19:00", "Salsa Class"),
                        ("2026-12-22", "19:00", "Salsa Class"),
                    ])
    by_date = {e["date"]: e for e in res.events}
    failed += check("occurrences keep DTEND and the override's own LOCATION",
                    by_date["2026-12-01"].get("end") == "20:00"
                    and by_date["2026-12-09"]["location"] == "Studio B")
    failed += check("a UTC DTSTART is shown in Eastern time (date AND clock)",
                    by_date["2026-12-02"]["time"] == "19:00")
    failed += check("last_activity points at the soonest expanded occurrence",
                    res.last_activity["date"] == "2026-12-01")

    res = run(ICS, {}, today=date(2026, 12, 1))
    failed += check("non-recurring events are still read in full (outside the window too)",
                    len(res.events) == 3)

    print("\n" + ("all ical tests passed" if not failed else f"{failed} FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
