"""Offline tests for the tribe (WordPress Events Calendar REST) and showpass fetchers.
Run: .venv/bin/python tests/test_tribe_showpass.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.showpass import events_from_results
from scrapers.tribe import events_from_payload


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


items = [
    {"title": "School Nite: Isabella&#8217;s Set", "start_date": "2026-10-22 19:00:00",
     "end_date": "2026-10-22 23:00:00", "all_day": False,
     "url": "https://www.longislandcityqueens.com/event/school-nite/",
     "venue": {"venue": "MoMA PS1", "address": "22-25 Jackson Avenue",
               "city": "Long Island City", "stateprovince": "NY", "zip": "11101"}},
    {"title": "Kids Climbing 10/13", "start_date": "2026-10-13 16:00:00",
     "end_date": "2026-10-13 18:00:00", "all_day": False, "url": "https://x/climb/",
     "venue": {"venue": "Brooklyn Boulders Queensbridge"}},
    {"title": "Arcade\xa0Science", "start_date": "2026-10-15 00:00:00",
     "end_date": "2026-10-15 23:59:59", "all_day": True, "url": "https://movingimage.org/event/arcade/",
     "venue": []},
]
agg = {"name": "Long Island City Partnership", "url": "https://www.longislandcityqueens.com",
       "fetch": {"type": "tribe", "url": "https://www.longislandcityqueens.com",
                 "attribute_venue": True, "exclude_venues": ["brooklyn boulders"]}}
evs, dropped = events_from_payload(agg, items)
check("excluded venue is dropped", dropped == 1 and len(evs) == 2)
ps1 = next(e for e in evs if e["title"].startswith("School Nite"))
check("attribute_venue files the event under its venue", ps1["community"] == "MoMA PS1")
check("entity-decoded title, local start/end kept",
      ps1["title"] == "School Nite: Isabella’s Set" and ps1["time"] == "19:00" and ps1["end"] == "23:00")
check("venue becomes a full address location",
      ps1["location"] == "MoMA PS1, 22-25 Jackson Avenue, Long Island City, NY, 11101")
arcade = next(e for e in evs if "Arcade" in e["title"])
check("all-day event has no time; nbsp normalized; empty venue list tolerated",
      arcade["time"] is None and arcade["title"] == "Arcade Science"
      and arcade["community"] == "Long Island City Partnership")

sp = events_from_results({"name": "Chocolate Factory Theater", "url": "https://c/"}, [
    {"name": "Liz Santoro + Pierre Godard", "starts_on": "2026-10-15T23:00:00Z",
     "ends_on": "2026-10-16T00:00:00Z", "frontend_details_url": "https://www.showpass.com/liz/"}])
check("showpass UTC start lands on the Eastern date and time",
      sp[0]["date"] == "2026-10-15" and sp[0]["time"] == "19:00" and sp[0]["end"] == "20:00")
check("showpass links the ticket page", sp[0]["url"] == "https://www.showpass.com/liz/")

print("\nall tribe/showpass tests passed")
