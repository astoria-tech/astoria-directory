"""Regression check for the deterministic schedule parser in scrapers/normalize.py.
Run standalone (no pytest):  .venv/bin/python tests/test_schedule.py
Cases are real schedule lines pulled from Socrates detail pages + venue prose.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.normalize import parse_schedule

CASES = [
    # (schedule line, expected {time, recurring, date})
    ("Every Sunday starting June 7 through September 27 | 10 – 11 am",
     {"time": "10:00", "recurring": {"freq": "weekly", "byday": "Sun"}, "date": None}),
    ("Sunset Meditation with Mindful Astoria Tuesdays till dusk | 7pm",
     {"time": "19:00", "recurring": {"freq": "weekly", "byday": "Tue"}, "date": None}),
    ("Saturday July 11, 2026 | 5 – 7:00pm Free with RSVP here",
     {"time": "17:00", "recurring": None, "date": "2026-07-11"}),
    ("Saturday, July 18 | 11 – 1pm ( Registration opens July 1 )",   # start flips to am
     {"time": "11:00", "recurring": None, "date": "2026-07-18"}),
    ("Sunday, September 20 | 12 – 2pm",
     {"time": "12:00", "recurring": None, "date": "2026-09-20"}),
    ("Trivia Tuesdays at 8pm",
     {"time": "20:00", "recurring": {"freq": "weekly", "byday": "Tue"}, "date": None}),
    ("Every Monday",
     {"time": None, "recurring": {"freq": "weekly", "byday": "Mon"}, "date": None}),
    ("First Wednesday of the month | 6:30pm",
     {"time": "18:30", "recurring": {"freq": "monthly", "byday": "Wed", "nth": 1}, "date": None}),
]


def main():
    failed = 0
    for text, want in CASES:
        got = parse_schedule(text)
        if got == want:
            print("PASS", repr(text))
        else:
            failed += 1
            print("FAIL", repr(text))
            print("   want", want)
            print("   got ", got)
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
