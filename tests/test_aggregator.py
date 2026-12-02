"""Regression check for the aggregator fetcher's scope gate (scrapers/aggregator.py).
Run standalone (no pytest):  .venv/bin/python tests/test_aggregator.py

Offline: a hand-trimmed iCal in the shape events.qns.com serves (The Events
Calendar). Locations are copied from the real feed on 2026-10-22.

What it guards:
  * with a `scope`, an event outside the neighborhood (Queens County Farm Museum
    in Floral Park, no ZIP) is dropped and counted in the note;
  * an "Astoria Blvd" address in East Elmhurst does not pass as Astoria;
  * every local address shape in that feed survives: ZIP + "Astoria", a park
    address with a bare ZIP, a venue with a doubled comma;
  * without a `scope`, nothing is filtered.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from scrapers import aggregator

failures = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        failures.append(name)


def vevent(uid, start, summary, location):
    loc = location.replace(",", "\\,")
    return (f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTART;TZID=America/New_York:{start}\r\n"
            f"SUMMARY:{summary}\r\nLOCATION:{loc}\r\n"
            f"URL:https://events.qns.com/event/{uid}/\r\nEND:VEVENT\r\n")


ICS = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\n"
       + vevent("relationshit", "20261024T170000", "Live storytelling show",
                "QED Astoria, 27-16 23rd Ave., Astoria, NY, 11105, United States")
       + vevent("cobain", "20261030T230000", "CASH COBAIN Live at Code Astoria",
                "Code Astoria, 20-30 Steinway St,, Astoria, NY, 11105, United States")
       + vevent("halfmarathon", "20261017T090000", "Bridge and a Slice Half Marathon",
                "Dutch Kills Playground, 36th Ave. & Crescent St., Astoria, 11106")
       + vevent("lic", "20261026T190000", "Waterfront Talk",
                "Hunters Point Library, 47-40 Center Blvd, Long Island City, NY 11109")
       + vevent("farm", "20261031T100000", "Halloween on the Farm",
                "Queens County Farm Museum, 73-50 Little Neck Parkway, Floral Park, NY, United States")
       + vevent("elmhurst", "20261031T120000", "Trunk or Treat",
                "Church Hall, 99-10 Astoria Blvd, East Elmhurst, NY, 11369, United States")
       + "END:VCALENDAR\r\n")

SCOPE = {"zips": ["11101", "11102", "11103", "11104", "11105", "11106", "11109"],
         "contains": [", Astoria,", ", Long Island City,"]}


class FakeHttp:
    def get_text(self, url, **kw):
        return ICS


def run(fetch):
    src = {"name": "QNS Events", "url": "https://events.qns.com/", "_category": "neighborhood",
           "fetch": {"type": "aggregator", "url": "https://events.qns.com/x/?ical=1", **fetch}}
    return aggregator.fetch(src, FakeHttp())


res = run({"scope": SCOPE})
titles = {e["title"] for e in res.events}
check("scope drops the Floral Park farm event", "Halloween on the Farm" not in titles)
check("scope keeps every local address shape",
      titles == {"Live storytelling show", "CASH COBAIN Live at Code Astoria",
                 "Bridge and a Slice Half Marathon", "Waterfront Talk"})
check("an Astoria Blvd address outside the ZIPs is not read as Astoria",
      "Trunk or Treat" not in titles)
check("the drops are counted in the note", res.note and "dropped 2" in res.note)
check("events still attribute to their host venue",
      {e["community"] for e in res.events} >= {"QED Astoria", "Code Astoria"})

res = run({})
check("no scope, nothing filtered", len(res.events) == 6 and not res.note)

print()
if failures:
    print(f"{len(failures)} FAILED")
    sys.exit(1)
print("all aggregator checks passed")
