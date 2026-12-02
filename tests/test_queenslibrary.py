"""Offline tests for the Queens Public Library fetcher's parsing (no browser).
Run: .venv/bin/python tests/test_queenslibrary.py
"""
import html
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.queenslibrary import BLOCKED, blocked_reason, events_from_records, parse_records


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


def card(job, rec):
    """One result card's inline script, encoded the way the site emits it."""
    raw = html.escape(json.dumps(rec), quote=True).replace("'", "\\'")
    return f"<script>arrJsonData_cal['{job}'] = '{raw}';</script>"


toddler = {"title": "Toddler Time", "callUrl": "/calendar/toddler-time/001-0926",
           "delivery_format": "In-Person", "staff_only": 0,
           # 2026-10-22 16:00 and 2026-10-29 16:00 Eastern
           "all_times": {"1792699200": "Oct 22, 4:00pm - 4:45pm",
                         "1793304000": "Oct 29, 4:00pm - 4:45pm"}}
virtual = {"title": "Online Résumé Clinic", "callUrl": "/calendar/x/002-0926",
           "delivery_format": "Virtual", "all_times": {"1792699200": "Oct 22, 4:00pm"}}
esol = {"title": "Fall26-ESOL (We Speak NYC)", "callUrl": "/calendar/esol/003-0926",
        "delivery_format": "In-Person", "all_times": {"1792699200": "Oct 22, 4:00pm"}}
cancelled = {"title": "CANCELLED: STEM Workshop", "callUrl": "/calendar/stem/004-0926",
             "delivery_format": "In-Person", "all_times": {"1792699200": "Oct 22, 4:00pm"}}
quote = {"title": "Broadway’s Kids' Club", "callUrl": "/calendar/kids/005-0926",
         "delivery_format": "In-Person", "all_times": {"1792699200": "Oct 22, 4:00pm"}}

page1 = card("001-0926", toddler) + card("002-0926", virtual) + card("003-0926", esol)
page2 = card("001-0926", toddler) + card("004-0926", cancelled) + card("005-0926", quote)
records = parse_records([page1, page2])
check("parses every record once across pages", len(records) == 5)
check("unescapes an apostrophe in a title", records["005-0926"]["title"] == "Broadway’s Kids' Club")

src = {"name": "Queens Public Library — Broadway (Astoria)", "url": "https://www.queenslibrary.org/",
       "fetch": {"type": "queenslibrary", "branch": "91200000", "exclude_titles": ["esol"]}}
events, skipped = events_from_records(src, records)
titles = sorted(e["title"] for e in events)
check("one event per session of a program", titles.count("Toddler Time") == 2)
check("virtual, excluded and cancelled programs are skipped", skipped == 3
      and not any("ESOL" in t or "Online" in t or "STEM" in t for t in titles))
t = next(e for e in events if e["title"] == "Toddler Time")
check("epoch converts to the Eastern date and time",
      t["date"] == "2026-10-22" and t["time"] == "16:00" and t["end"] == "16:45")
check("url is the absolute detail page",
      t["url"] == "https://www.queenslibrary.org/calendar/toddler-time/001-0926")

rejected = ("<html><head><title>Request Rejected</title></head><body>The requested URL "
            "was rejected. Please consult with your administrator.</body></html>")
check("the WAF rejection page is an error, not an empty calendar",
      blocked_reason([rejected], parse_records([rejected])) == BLOCKED)
check("a page with no records is an error even without the rejection text",
      blocked_reason(["<html><body>nothing</body></html>"], {}) is not None)
check("a page with records is not blocked", blocked_reason([page1], records) is None)

print("\nall queenslibrary tests passed")
