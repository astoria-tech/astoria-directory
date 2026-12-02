"""Regression check for the Bookmanager fetcher (scrapers/bookmanager.py).
Run standalone (no pytest):  .venv/bin/python tests/test_bookmanager.py

Offline: serves a trimmed real payload (scripts/fixtures/bookmanager/, captured
from store 237163 = Astoria Bookshop on 2026-09-23) so it never touches the
network.

What it guards:
  * every event links to its OWN page, <site>/events/<id> — the whole reason
    this fetcher replaced a `rendered` pass that linked everything to /events;
  * the date comes from `date` (YYYYMMDD, local), never `original_date` (the
    series' first occurrence), and the local HH:MM:SS clock isn't shifted;
  * location: None for at-the-shop events (so the curated `venue` applies), the
    real address for offsite ones.
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from scrapers import bookmanager

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "bookmanager",
                       "events.json")
PAGE = "https://astoriabookshop.com/events"
SITE = "https://astoriabookshop.com"


class FakeHttp:
    """Answers session/get and a paginated event/v2/list from the fixture."""

    def __init__(self, rows=None):
        if rows is None:
            with open(FIXTURE, encoding="utf-8") as fh:
                rows = json.load(fh)["rows"]
        self.rows = rows
        self.calls = []

    def post_json(self, url, fields, headers=None):
        self.calls.append((url, dict(fields), dict(headers or {})))
        if url.endswith("/customer/session/get"):
            return {"session_id": "SESS123", "logged_in": False}
        if url.endswith("/customer/event/v2/list"):
            if fields.get("session_id") != "SESS123":
                return {"error": "session_id is required", "code": 0}
            off, lim = int(fields["offset"]), int(fields["limit"])
            return {"rows": self.rows[off:off + lim]}
        raise AssertionError(f"unexpected POST {url}")


SOURCE = {
    "name": "Astoria Bookshop Book Clubs",
    "url": "https://astoriabookshop.com/book-clubs/book-clubs",
    "_community": "Astoria Bookshop Book Clubs",
    "_category": "books",
    "fetch": {"type": "bookmanager", "store_id": 237163, "url": PAGE},
}

failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
    if not cond:
        failures.append(name)


def main():
    bookmanager._today = lambda: datetime.date(2026, 9, 23)
    http = FakeHttp()
    res = bookmanager.fetch(SOURCE, http)
    by_url = {e["url"]: e for e in res.events}

    # --- the request ---------------------------------------------------------
    sess_call, list_call = http.calls[0], http.calls[1]
    check("opens a session first",
          sess_call[0] == "https://api.bookmanager.com/customer/session/get"
          and sess_call[1]["store_id"] == 237163
          and sess_call[1]["session_id"] == "undefined", repr(sess_call[:2]))
    check("lists with that session, from today (Eastern), for the store",
          list_call[0] == "https://api.bookmanager.com/customer/event/v2/list"
          and list_call[1]["session_id"] == "SESS123"
          and list_call[1]["start_date"] == "20260923"
          and list_call[1]["uuid"] == sess_call[1]["uuid"], repr(list_call[1]))
    check("sends the store site as Referer",
          list_call[2].get("Referer") == SITE + "/", repr(list_call[2]))

    # --- ids -> per-event urls ------------------------------------------------
    check("all in-area fixture rows become events (Brooklyn dropped)", len(res.events) == 6,
          f"got {len(res.events)}")
    check("every event links to its own /events/<id> page",
          all(e["url"].startswith(SITE + "/events/") and e["url"] != PAGE
              and e["source_url"] == e["url"] for e in res.events),
          repr([e["url"] for e in res.events]))

    story = by_url.get(SITE + "/events/6090520260929")
    check("one-off event keyed by its composite id", story is not None)
    if story:
        check("date from `date` YYYYMMDD", story["date"] == "2026-09-29",
              repr(story["date"]))
        check("local start time untouched (11:30:00 -> 11:30)",
              story["time"] == "11:30", repr(story["time"]))
        check("end time carried", story.get("end") == "12:30",
              repr(story.get("end")))
        check("'in-store' emits no location (curated venue applies)",
              story["location"] is None, repr(story["location"]))

    # recurring occurrence: original_date is 20260104, the occurrence is 10/04
    sunday = by_url.get(SITE + "/events/3815320261004")
    check("recurring occurrence has its own page", sunday is not None)
    if sunday:
        check("occurrence date, NOT the series' original_date",
              sunday["date"] == "2026-10-04", repr(sunday["date"]))
        check("2026-10-04 is a Sunday (the page prints 'Sunday Oct 4th')",
              datetime.date(2026, 10, 4).strftime("%A") == "Sunday")
        check("empty location_text emits no location", sunday["location"] is None)

    tarot = by_url.get(SITE + "/events/4647420260929")
    check("'in store' (no hyphen) emits no location",
          tarot is not None and tarot["location"] is None,
          repr(tarot and tarot["location"]))
    show = by_url.get(SITE + "/events/4500020261001")
    check("'in store, <shop address>' emits no location",
          show is not None and show["location"] is None,
          repr(show and show["location"]))

    # --- offsite ----------------------------------------------------------------
    qed = by_url.get(SITE + "/events/6261420261005")
    check("offsite event exists", qed is not None)
    if qed:
        check("offsite event carries the real venue address",
              qed["location"] == "QED Astoria, 27-16 23rd Ave, Astoria NY 11105",
              repr(qed["location"]))
        check("evening time: 19:00-21:30 (page prints 7:00 PM - 9:30 PM)",
              qed["time"] == "19:00" and qed.get("end") == "21:30",
              f"{qed['time']!r}-{qed.get('end')!r}")
        check("leading [offsite!] flag stripped from the title",
              qed["title"] == "A Monday Night Creature Feature", repr(qed["title"]))
    check("Brooklyn offsite event (NY 11211) dropped as out of area",
          SITE + "/events/6402920261102" not in by_url)
    check("out-of-area drop counted in the note",
          "1 offsite event(s) outside" in (res.note or ""), repr(res.note))
    lic = next((e for e in res.events if "Greats of Craft" in (e["location"] or "")), None)
    check("LIC offsite event (NY 11101) kept, whitespace collapsed",
          lic is not None and lic["location"]
          == "The Greats of Craft, 10-15 43rd Ave, Long Island City, NY 11101",
          repr(lic and lic["location"]))
    sold = by_url.get(SITE + "/events/6179620261022")
    check("stacked flags ([offsite -- evening] [SOLD OUT]) all stripped",
          sold is not None and not sold["title"].startswith("["),
          repr(sold and sold["title"]))

    check("last_activity points at the soonest event's own page",
          res.last_activity and res.last_activity["date"] == "2026-09-29"
          and res.last_activity["source_url"] == SITE + "/events/6090520260929",
          repr(res.last_activity))

    # --- pagination --------------------------------------------------------------
    with open(FIXTURE, encoding="utf-8") as fh:
        base = json.load(fh)["rows"][0]
    many = []
    for i in range(bookmanager.PAGE_SIZE + 3):
        r = dict(base, id=1000000000000 + i)
        many.append(r)
    ph = FakeHttp(many)
    paged = bookmanager.fetch(SOURCE, ph)
    lists = [c for c in ph.calls if c[0].endswith("/event/v2/list")]
    check("paginates by offset until a short page",
          len(lists) == 2 and lists[1][1]["offset"] == bookmanager.PAGE_SIZE
          and len(paged.events) == bookmanager.PAGE_SIZE + 3,
          f"{len(lists)} list calls, {len(paged.events)} events")

    # --- empty vs broken -------------------------------------------------------
    empty = bookmanager.fetch(SOURCE, FakeHttp([]))
    check("empty list yields a diagnostic note, not events",
          not empty.events and "returned=0" in (empty.note or ""),
          repr(empty.note))

    class NoSession(FakeHttp):
        def post_json(self, url, fields, headers=None):
            if url.endswith("/session/get"):
                return {}
            return super().post_json(url, fields, headers)

    try:
        bookmanager.fetch(SOURCE, NoSession([]))
        raised = False
    except ValueError:
        raised = True
    check("missing session_id raises (refresh records it as an error)", raised)

    print()
    if failures:
        print(f"{len(failures)} FAILURE(S): {', '.join(failures)}")
        return 1
    print("all bookmanager checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
