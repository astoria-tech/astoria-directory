"""Regression check for the NYC community-board fetcher (scrapers/nyccb.py).
Run standalone (no pytest):  .venv/bin/python tests/test_nyccb.py

Offline: serves a saved copy of the Queens CB1 calendar page
(scripts/fixtures/nyccb/calendar.html) so the test never touches the network.

**The bug this exists to prevent.** CB1 was curated as a synthesized recurrence
rule — `{freq: monthly, byday: Tue, nth: 3}` — because the nyc.gov page had "no
clean feed". The page's own prose does say "the third Tuesday of each month",
and nine of the ten published 2026-27 dates are indeed the 3rd Tuesday. But
September 2026 is NOT: the board meets Tuesday the 22nd (the 4th) at 6:00 PM,
not the 15th at 6:30. A rule that is right 90% of the time is wrong exactly when
a neighbor is standing outside a locked hall. So we parse the published list and
never infer the date. `test_september_is_the_published_date_not_the_third_tuesday`
is that guard — if someone "simplifies" this back into an nth-weekday rule, it
fails loudly.

The page is hand-maintained HTML, so the other tests pin the quirks that a naive
parse gets wrong: a struck-through CANCELLED row, an EMPTY strikethrough left
behind mid-list (which must not eat the date next to it), and "(HS)" holiday
markers glued to the date text.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from scrapers import nyccb

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "nyccb",
                       "calendar.html")
PAGE = "https://www.nyc.gov/site/queenscb1/calendar/calendar.page"
MARQUEE = "The Marquee at Astoria, 25-22 Astoria Blvd"


class FakeHttp:
    """Serves the saved calendar page for any URL."""

    def __init__(self):
        self.urls = []

    def get_text(self, url, accept=None):
        self.urls.append(url)
        with open(FIXTURE, encoding="utf-8") as fh:
            return fh.read()


SOURCE = {
    "name": "Queens Community Board 1",
    "url": PAGE,
    "_community": "Queens Community Board 1",
    "_category": "neighborhood",
    "fetch": {"type": "nyccb", "url": PAGE, "venue": MARQUEE},
}

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok  {name}")
    else:
        failures.append(f"{name}{': ' + detail if detail else ''}")
        print(f"  FAIL {name}{': ' + detail if detail else ''}")


def run():
    result = nyccb.fetch(SOURCE, FakeHttp())
    evs = result.events
    by_date = {e["date"]: e for e in evs if "Full Board" in e["title"]}
    board = sorted(by_date)

    print("no error / note")
    check("fetch returns no error", result.error is None, str(result.error))

    print("\nthe September exception (the whole reason this parser exists)")
    sep = by_date.get("2026-09-22")
    check("test_september_is_the_published_date_not_the_third_tuesday",
          sep is not None and "2026-09-15" not in by_date,
          f"board dates: {board}")
    check("September's published 6:00 PM start overrides the 6:30 default",
          sep is not None and sep["time"] == "18:00",
          sep and sep["time"])

    print("\nfull board list")
    check("all ten published full-board dates parsed",
          board == ["2026-09-22", "2026-10-20", "2026-11-17", "2026-12-15",
                    "2027-01-19", "2027-02-16", "2027-03-16", "2027-04-20",
                    "2027-05-18", "2027-06-15"],
          str(board))
    check("dates with no printed time default to 6:30 PM",
          all(by_date[d]["time"] == "18:30" for d in board if d != "2026-09-22"),
          str({d: by_date[d]["time"] for d in board}))
    check("full board events carry the configured venue",
          all(by_date[d]["location"] == MARQUEE for d in board))

    print("\ncommittee meetings")
    land = sorted(e["date"] for e in evs if "Land Use" in e["title"])
    check("Land Use & Zoning: all ten dates",
          land == ["2026-09-09", "2026-10-07", "2026-11-04", "2026-12-02",
                   "2027-01-07", "2027-02-03", "2027-03-03", "2027-04-07",
                   "2027-05-05", "2027-06-02"], str(land))
    check("committee title names the committee",
          any(e["title"] == "Queens Community Board 1 — Land Use & Zoning Committee"
              for e in evs),
          str(sorted({e["title"] for e in evs})))
    check("committees inherit the 6:30 PM default",
          all(e["time"] == "18:30" for e in evs if "Land Use" in e["title"]))
    check("committee events emit NO location, so the curated venue can win",
          all(e.get("location") is None for e in evs if "Committee" in e["title"]))
    check("the ampersand in 'Land Use & Zoning' is decoded, not '&amp;'",
          not any("&amp;" in e["title"] for e in evs))
    check("Environmental/Sanitation: five dates",
          len([e for e in evs if "Environmental" in e["title"]]) == 5)
    check("Transportation: five dates",
          len([e for e in evs if "Transportation" in e["title"]]) == 5)
    check("Housing: five dates",
          len([e for e in evs if "Housing" in e["title"]]) == 5)
    check("Consumer Affairs: ten dates",
          len([e for e in evs if "Consumer Affairs" in e["title"]]) == 10)
    check("Health and Human Services: one date",
          len([e for e in evs if "Health and Human" in e["title"]]) == 1)

    print("\nthe hand-maintained-HTML quirks")
    check("a struck-through CANCELLED meeting is not published",
          not any(e["date"] == "2026-09-14" for e in evs),
          str([e["title"] for e in evs if e["date"] == "2026-09-14"]))
    check("Public Safety has no surviving meetings (its only one was cancelled)",
          not any("Public Safety" in e["title"] for e in evs))
    parks = sorted(e["date"] for e in evs if "Parks" in e["title"])
    check("an EMPTY strikethrough mid-list does not eat the dates around it",
          parks == ["2026-10-05", "2026-12-07", "2027-02-01", "2027-04-05",
                    "2027-06-07"], str(parks))
    check("the '(HS)' holiday marker is stripped from titles",
          not any("(HS)" in e["title"] for e in evs))

    print("\nthe weekday guard (the page contradicts itself four times)")
    # nyc.gov prints a weekday next to most dates and gets four of them wrong —
    # verified by hand: Consumer Affairs meets Thursdays and 2027-04-08 IS a
    # Thursday (the printed "Tuesday" is the typo); Land Use & Zoning meets
    # Wednesdays and both 2026-10-07 and 2027-04-07 ARE Wednesdays. Only
    # 2027-01-07 is genuinely ambiguous (a Thursday, on a Wednesday committee —
    # they may have meant the 6th). We publish the DATE and flag the conflict,
    # because guessing which half was meant is how this source broke last time.
    flagged = nyccb.weekday_mismatches(FakeHttp().get_text(PAGE))
    flagged_dates = sorted(f.split(": ")[0].split()[-1] for f in flagged)
    check("the guard flags exactly the page's four contradictory rows",
          flagged_dates == ["2026-10-07", "2027-01-07", "2027-04-07", "2027-04-08"],
          str(flagged))
    check("a contradictory row is still published, using the printed date",
          {"2026-10-07", "2027-01-07", "2027-04-07", "2027-04-08"}
          <= {e["date"] for e in evs})
    check("the mismatch is surfaced in the fetch note, not swallowed",
          result.note is not None and "weekday" in result.note,
          str(result.note))

    print("\nnormalization")
    check("every event is dated and titled", all(e["date"] and e["title"] for e in evs))
    check("category inherited from the source", all(e["category"] == "neighborhood" for e in evs))
    check("community inherited from the source",
          all(e["community"] == "Queens Community Board 1" for e in evs))
    check("source_url points at the calendar page",
          all(e["source_url"] == PAGE for e in evs))
    check("no duplicate title+date rows",
          len({(e["title"], e["date"]) for e in evs}) == len(evs))
    check("last_activity reports the most recent past meeting or None",
          result.last_activity is None or "date" in result.last_activity)

    print(f"\n{len(evs)} events parsed")
    if failures:
        print(f"\n{len(failures)} FAILURE(S):")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    print("\nall checks passed")


if __name__ == "__main__":
    run()
