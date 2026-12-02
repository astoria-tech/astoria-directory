"""Regression check for the SculptureCenter fetcher (scrapers/sculpturecenter.py).
Run standalone (no pytest):  .venv/bin/python tests/test_sculpturecenter.py

Offline: serves pages saved from sculpture-center.org on 2026-11-28 (trimmed;
the events page keeps its Upcoming grid and the first few Archive cards) from
tests/fixtures/sculpturecenter/.

What it guards:
  * only the Upcoming grid is followed, never the Archive of past events;
  * the date and the time share one line ("Thu, Dec 10, 2026, 6:30–8pm") and
    both come out right, end time included;
  * in-house events emit no location (the curated `venue` pins them);
  * an "Off-Site Program" in Manhattan is dropped, one in the neighborhood is
    kept with its own address.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from scrapers import sculpturecenter

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sculpturecenter")
BASE = "https://www.sculpture-center.org"
LIST = BASE + "/events/"
PAGES = {
    LIST: "events.html",
    BASE + "/events/15067/pat-oleszko-fool-disclosure-book-launch": "event_15067.html",
    BASE + "/events/15062/off-site-program-war-trash": "event_15062.html",
}

SOURCE = {
    "name": "SculptureCenter",
    "url": LIST,
    "_community": "SculptureCenter",
    "_category": "arts",
    "fetch": {"type": "sculpturecenter", "url": LIST},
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
    def __init__(self):
        self.urls = []

    def get_text(self, url, accept=None, attempts=3):
        self.urls.append(url)
        if url not in PAGES:
            raise OSError(f"404 {url}")
        return read(PAGES[url])


def main():
    links = sculpturecenter.upcoming_links(read("events.html"), LIST)
    check("three Upcoming links, no Archive", links is not None and len(links) == 3
          and all(int(u.split("/")[4]) >= 15062 for u in links), str(links))

    http = FakeHttp()
    res = sculpturecenter.fetch(SOURCE, http)
    by_url = {e["url"].split("/")[4]: e for e in res.events}
    for e in res.events:
        print("      ", e["date"], e["time"], e.get("end"), e["title"])

    ev = by_url.get("15067")
    check("book launch: date + time + end from one line",
          ev and (ev["date"], ev["time"], ev.get("end")) == ("2026-12-10", "18:30", "20:00"),
          str(ev and (ev["date"], ev["time"], ev.get("end"))))
    check("in-house event emits no location", ev and ev["location"] is None)
    check("links to its own page",
          ev and ev["url"] == BASE + "/events/15067/pat-oleszko-fool-disclosure-book-launch")
    check("Manhattan off-site program dropped", "15062" not in by_url)
    check("drop counted in the note", "off-site" in (res.note or ""), str(res.note))
    # 15078 has no fixture page (FakeHttp 404s), so it is counted, not invented
    check("unreadable page counted, not published", "15078" not in by_url
          and "without a readable date" in (res.note or ""))

    local = read("event_15062.html").replace("63 Fifth Avenue", "5-25 46th Avenue").replace(
        "New York, NY 10003", "Long Island City, NY 11101")
    ev, why = sculpturecenter.parse_event(local, BASE + "/events/15062/x", SOURCE)
    check("neighborhood off-site program kept with its address",
          ev and "11101" in (ev["location"] or "") and ev["time"] == "15:00"
          and ev.get("end") == "17:30", str(ev and (ev["location"], ev["time"], why)))

    no_zip = read("event_15062.html").replace("New York, NY 10003", "Manhattan")
    ev, why = sculpturecenter.parse_event(no_zip, BASE + "/events/15062/x", SOURCE)
    check("off-site without a ZIP dropped (fail-closed)", ev is None and why == "offsite")

    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all passed")


if __name__ == "__main__":
    main()
