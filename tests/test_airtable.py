"""Regression check for the Airtable shared-Interface fetcher (scrapers/airtable.py).
Run standalone (no pytest):  .venv/bin/python tests/test_airtable.py

Uses a saved capture of 31st Ave Open Street's events Interface
(fixtures/airtable/): the iframe on their events page, the embed page's
accessPolicy, and the Events table's schema + preloaded rows from
readForSharedPages. Offline and deterministic. Verifies events page -> embed ->
data, select-label times, lookup dates, and the two loud-failure guards (embed
gone from the page, column renamed).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import airtable
from scrapers.airtable import _clock

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "airtable")
EMBED = "https://airtable.com/embed/appzf33AaJ5Yi6GdD/shronySuDnT9YfvJs"
EVENTS_PAGE = "https://www.31staveopenstreet.org/events"


def _read(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return fh.read()


class FakeResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.text)


class FakeSession:
    """Serves the embed page, then the data call — and records what was asked."""

    def __init__(self):
        self.calls = []

    def get(self, url, timeout=None, headers=None):
        self.calls.append((url, headers or {}))
        if "/embed/" in url:
            return FakeResponse(_read("embed.html"))
        return FakeResponse(_read("shared_page.json"))


class FakeHttp:
    timeout = 15

    def __init__(self, page="events_page.html"):
        self.session = FakeSession()
        self.page = page
        self.pages_read = []

    def get_text(self, url, accept=None, attempts=3):
        self.pages_read.append(url)
        return _read(self.page) if self.page else "<html><body>No events.</body></html>"


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def source(**fetch):
    return {"name": "31st Ave Open Street", "url": EVENTS_PAGE,
            "_community": "31st Ave Open Street", "_category": "neighborhood",
            "fetch": {"type": "airtable", "url": EVENTS_PAGE, **fetch}}


def main():
    failed = 0

    # --- unit: select-label clock times ---
    failed += check("12:30 PM -> 12:30", _clock("12:30 PM") == "12:30")
    failed += check("1:00 PM -> 13:00", _clock("1:00 PM") == "13:00")
    failed += check("7 pm -> 19:00", _clock("7 pm") == "19:00")
    failed += check("12:00 AM -> 00:00", _clock("12:00 AM") == "00:00")
    failed += check("non-time label -> None", _clock("All day") is None)

    # --- integration: events page -> embed -> readForSharedPages -> events ---
    http = FakeHttp()
    result = airtable.fetch(source(), http)
    data_url, data_headers = http.session.calls[-1]
    failed += check("reads the org's events page first", http.pages_read == [EVENTS_PAGE])
    failed += check("follows the iframe it embeds",
                    http.session.calls[0][0] == EMBED)
    failed += check("data call loads the Interface page named in the policy",
                    "pagouBnWKER1ablP4" in data_url and "readForSharedPages" in data_url)
    failed += check("data call sends the application id header",
                    data_headers.get("x-airtable-application-id") == "appzf33AaJ5Yi6GdD")
    failed += check("no error", result.error is None)
    failed += check("all 36 preloaded rows become events", len(result.events) == 36)

    by_title = {(e["date"], e["title"]): e for e in result.events}
    fair = by_title.get(("2026-10-17", "NY LGBT Network Coming Out Street Fair"), {})
    failed += check("street fair dated from the lookup column", bool(fair))
    failed += check("street fair 12:30-18:00",
                    fair.get("time") == "12:30" and fair.get("end") == "18:00")
    swap = by_title.get(("2026-10-11", "Plant Swap"), {})
    failed += check("plant swap 13:00-15:00",
                    swap.get("time") == "13:00" and swap.get("end") == "15:00")
    failed += check("events link to the org's own events page",
                    all(e["url"] == EVENTS_PAGE for e in result.events))
    failed += check("events inherit the community",
                    all(e["community"] == "31st Ave Open Street" for e in result.events))
    failed += check("last_activity is the soonest date",
                    result.last_activity and result.last_activity["date"]
                    == min(e["date"] for e in result.events))

    # --- a bare embed URL works too, linking to the community's own page ---
    bare = FakeHttp()
    direct = airtable.fetch(source(url=EMBED), bare)
    failed += check("bare embed url: no page fetch", bare.pages_read == [])
    failed += check("bare embed url: same 36 events", len(direct.events) == 36)
    failed += check("bare embed url: events link to the community url",
                    all(e["url"] == EVENTS_PAGE for e in direct.events))

    # --- guard: embed gone from the page is a visible error, not a stale scrape ---
    gone = airtable.fetch(source(), FakeHttp(page=None))
    failed += check("no embed on the page -> error naming it",
                    not gone.events and "no Airtable embed" in (gone.error or ""))

    # --- guard: a renamed column is a visible note, not silent garbage ---
    renamed = airtable.fetch(source(columns={"title": "Event Name"}), FakeHttp())
    failed += check("renamed title column -> no events + a note",
                    not renamed.events and "Event Name" in (renamed.note or ""))

    print(f"\n{'ALL PASS' if not failed else f'{failed} FAILED'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
