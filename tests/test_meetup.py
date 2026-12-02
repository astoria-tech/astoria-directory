"""Regression check for the meetup fetcher's `exclude_titles` option.
Run standalone (no pytest):  .venv/bin/python tests/test_meetup.py

Offline: a FakeHttp serves an inline iCal shaped like Mindful Astoria's feed,
which keeps a paused weekly sit on its calendar under a "*PAUSED ...*" title.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import meetup

ICAL = "\r\n".join([
    "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Meetup//Meetup Calendar 1.0//EN",
    "BEGIN:VEVENT", "UID:a@meetup.com",
    "DTSTART;TZID=America/New_York:20990930T190000",
    "SUMMARY:WEDNESDAY WEEKLY MEDITATION gathering",
    "URL:https://www.meetup.com/mindful-astoria/events/1/", "END:VEVENT",
    "BEGIN:VEVENT", "UID:b@meetup.com",
    "DTSTART;TZID=America/New_York:20991005T200000",
    "SUMMARY:*PAUSED UNTIL FURTHER NOTICE*: Monday 8pm Silent Community Meditation",
    "URL:https://www.meetup.com/mindful-astoria/events/2/", "END:VEVENT",
    "END:VCALENDAR", ""])


class FakeHttp:
    def get_text(self, url, accept=None, attempts=3):
        return ICAL


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def main():
    failed = 0
    base = {"name": "Mindful Astoria",
            "fetch": {"type": "meetup", "url": "https://www.meetup.com/mindful-astoria/"}}

    plain = meetup.fetch(base, FakeHttp())
    failed += check("without exclude_titles both listings publish", len(plain.events) == 2)
    failed += check("without exclude_titles there is no note", plain.note is None)

    src = {**base, "fetch": {**base["fetch"], "exclude_titles": ["paused"]}}
    res = meetup.fetch(src, FakeHttp())
    titles = [e["title"] for e in res.events]
    failed += check("paused listing dropped (case-insensitive)",
                    titles == ["WEDNESDAY WEEKLY MEDITATION gathering"])
    failed += check("drop counted in the note", "dropped 1" in (res.note or ""))
    failed += check("kept event keeps its own meetup url",
                    res.events and res.events[0]["url"].endswith("/events/1/"))

    # include_titles: the allow-list for a citywide group with one Astoria session.
    src = {**base, "fetch": {**base["fetch"], "include_titles": ["wednesday"]}}
    res = meetup.fetch(src, FakeHttp())
    failed += check("include_titles keeps only matching listings (case-insensitive)",
                    [e["title"] for e in res.events] == ["WEDNESDAY WEEKLY MEDITATION gathering"])
    failed += check("include_titles skip counted in the note", "skipped 1" in (res.note or ""))
    src = {**base, "fetch": {**base["fetch"], "include_titles": ["astoria, queens"]}}
    res = meetup.fetch(src, FakeHttp())
    failed += check("include_titles with no match -> empty, never the whole citywide feed",
                    not res.events and "skipped 2" in (res.note or ""))

    print()
    if failed:
        print(f"{failed} check(s) FAILED")
        sys.exit(1)
    print("all meetup checks passed")


if __name__ == "__main__":
    main()
