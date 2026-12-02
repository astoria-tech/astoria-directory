"""Regression check for the Squarespace fetcher (scrapers/squarespace.py).
Run standalone (no pytest):  .venv/bin/python tests/test_squarespace.py

Offline: the http client is a stub that serves inline JSON per URL.

What it guards is the month boundary. A calendar-view collection (Jazz
Generation's /events, which carries DiWine's Thursday jazz) returns ONE month of
`items` per page. Reading only the first page, DiWine went empty on 2026-09-25:
its last September night had passed and the five October nights sat on the next
page. The fetcher now pulls the next month once. It derives that month from
`monthFilter`, because on 2026-11-30 Squarespace's `nextPageUrl` named November
itself (the current month) and the follow re-read the same page.
"""
import os
import sys
from datetime import UTC, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import squarespace

BASE = "https://jazzgeneration.org/events"
NEXT = "?month=october-2026&view=calendar"


def _ms(dt):
    return int(dt.timestamp() * 1000)


NOW = datetime.now(UTC)
PAST = _ms(NOW - timedelta(days=2))
SOON = _ms(NOW + timedelta(days=3))
LATER = _ms(NOW + timedelta(days=10))
LOC = {"addressTitle": "DIWINE BAR", "addressLine1": "41-15 31st Avenue"}


def _item(id_, title, start, loc=LOC):
    return {"id": id_, "title": title, "startDate": start,
            "fullUrl": f"/events/{id_}", "location": loc}


PAGE1 = {"items": [_item("a", "TIM NORTON TRIO AT DIWINE BAR", PAST),
                   _item("b", "Some Brooklyn Show", SOON, {"addressTitle": "Elsewhere"})],
         "pagination": {"nextPageUrl": NEXT}}
PAGE2 = {"items": [_item("c", "TIM NORTON TRIO AT DIWINE BAR", LATER),
                   _item("b", "Some Brooklyn Show", SOON, {"addressTitle": "Elsewhere"})],
         "pagination": {"nextPageUrl": "?month=november-2026&view=calendar"}}


DEC = "?month=december-2026&view=calendar"
NOV_FILTER = 1793505600000          # 2026-11-01 00:00 America/New_York
DEC_FILTER = 1796101200000          # 2026-12-01 00:00 America/New_York


class UrlHttp:
    """Serves pages by exact URL; records every call."""
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get_json(self, url):
        self.calls.append(url)
        if url not in self.routes:
            raise AssertionError(f"unexpected url {url}")
        return self.routes[url]


class StubHttp:
    def __init__(self, pages, fail_next=False):
        self.pages, self.fail_next, self.calls = pages, fail_next, []

    def get_json(self, url):
        self.calls.append(url)
        if url == BASE + "?format=json":
            return self.pages[0]
        if url == BASE + NEXT + "&format=json":
            if self.fail_next:
                raise RuntimeError("boom")
            return self.pages[1]
        raise AssertionError(f"unexpected url {url}")


def _src(filt=None):
    fetch = {"type": "squarespace", "url": BASE}
    if filt:
        fetch["filter"] = {"contains": filt}
    return {"name": "DiWine Bar", "url": BASE, "fetch": fetch}


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def main():
    failed = 0

    http = StubHttp([PAGE1, PAGE2])
    res = squarespace.fetch(_src("diwine"), http)
    titles = [e["title"] for e in res.events]
    failed += check("follows nextPageUrl once (2 fetches, not 3)", len(http.calls) == 2)
    failed += check("next month's DiWine night is found when this month's has passed",
                    titles == ["TIM NORTON TRIO AT DIWINE BAR"])

    http = StubHttp([PAGE1, PAGE2])
    res = squarespace.fetch(_src(), http)
    failed += check("an item on both pages is kept once",
                    sorted(e["title"] for e in res.events)
                    == ["Some Brooklyn Show", "TIM NORTON TRIO AT DIWINE BAR"])

    http = StubHttp([PAGE1, PAGE2], fail_next=True)
    res = squarespace.fetch(_src(), http)
    failed += check("a failed second page keeps the first page's items",
                    [e["title"] for e in res.events] == ["Some Brooklyn Show"])

    http = StubHttp([{"upcoming": [_item("u", "Upcoming Show", SOON)],
                      "pagination": {"nextPageUrl": NEXT}}, PAGE2])
    res = squarespace.fetch(_src(), http)
    failed += check("an /events collection with `upcoming` does not paginate",
                    len(http.calls) == 1 and [e["title"] for e in res.events] == ["Upcoming Show"])

    http = StubHttp([{"upcoming": [_item("x", "CANCELLED: Outdoor Movie: Jurassic Park", SOON),
                                   _item("y", "Canceled - Yoga", SOON),
                                   _item("z", "Cancellation Policy Workshop", SOON)]}, PAGE2])
    res = squarespace.fetch(_src(), http)
    failed += check("a called-off listing is dropped, a title merely starting 'Cancel' is not",
                    [e["title"] for e in res.events] == ["Cancellation Policy Workshop"])

    src = _src()
    src["fetch"]["exclude_titles"] = ["happy hour"]
    http = StubHttp([{"upcoming": [_item("h", "HAPPY HOUR! $10 MARGS, $5 DRAFTS", SOON),
                                   _item("t", "TRIVIA *PLAY TO WIN*", SOON)]}, PAGE2])
    res = squarespace.fetch(src, http)
    failed += check("exclude_titles drops a matching listing (case-insensitive) and notes it",
                    [e["title"] for e in res.events] == ["TRIVIA *PLAY TO WIN*"]
                    and "exclude_titles dropped 1" in (res.note or ""))

    http = StubHttp([{"upcoming": [_item("h", "Happy Hour", SOON)]}, PAGE2])
    res = squarespace.fetch(src, http)
    failed += check("a collection emptied by exclude_titles says so in its note",
                    not res.events and "exclude_titles dropped 1" in (res.note or ""))

    # The 2026-11-30 break: no ?month= on the request, so nextPageUrl names the
    # CURRENT month. monthFilter says November, so the follow must ask for December.
    stale = {"items": [_item("a", "TIM NORTON TRIO AT DIWINE BAR", PAST)],
             "monthFilter": NOV_FILTER,
             "pagination": {"nextPageUrl": "?month=november-2026&amp;view=calendar"}}
    http = UrlHttp({BASE + "?format=json": stale,
                    BASE + DEC + "&format=json": {"items": [
                        _item("d", "TIM NORTON TRIO AT DIWINE BAR", LATER)]}})
    res = squarespace.fetch(_src("diwine"), http)
    failed += check("next month comes from monthFilter, not a stale nextPageUrl",
                    http.calls[-1] == BASE + DEC + "&format=json"
                    and [e["title"] for e in res.events] == ["TIM NORTON TRIO AT DIWINE BAR"])

    dec = {"items": [_item("a", "X", PAST)], "monthFilter": DEC_FILTER}
    jan = BASE + "?month=january-2027&view=calendar&format=json"
    http = UrlHttp({BASE + "?format=json": dec, jan: {"items": []}})
    squarespace.fetch(_src(), http)
    failed += check("December rolls over to January of the next year", http.calls[-1] == jan)

    amp = {"items": [_item("a", "X", PAST)],
           "pagination": {"nextPageUrl": "?month=october-2026&amp;view=calendar"}}
    http = UrlHttp({BASE + "?format=json": amp, BASE + NEXT + "&format=json": {"items": []}})
    squarespace.fetch(_src(), http)
    failed += check("without monthFilter, an &amp; in nextPageUrl is unescaped",
                    http.calls[-1] == BASE + NEXT + "&format=json")

    print("\n" + ("all squarespace tests passed" if not failed else f"{failed} FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
