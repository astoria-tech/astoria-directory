"""Regression check for the eventbrite organizer fetcher (scrapers/eventbrite.py).
Run standalone (no pytest):  .venv/bin/python tests/test_eventbrite.py

Uses saved Eventbrite HTML fixtures (scripts/fixtures/eventbrite/) so the test is
offline and deterministic. Verifies the two things that make this fetcher
special: (1) it finds event links in the organizer page's embedded data, and
(2) the neighborhood ZIP gate keeps the Astoria event and drops the Manhattan one.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import eventbrite
from scrapers.eventbrite import NEIGHBORHOOD_ZIPS, _in_neighborhood

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "eventbrite")
ORG_URL = "https://www.eventbrite.com/o/brolly-dating-121412577179"

# Map every event URL the org page lists to the fixture that stands in for it.
# The org page lists 5 events; we provide the Astoria one (accept, 11105) and a
# Manhattan one (reject, 10019). Unmapped URLs return "" (no JSON-LD -> 0 events),
# which also exercises "a detail page we can't parse just yields nothing".
EVENT_FIXTURES = {
    "music-lovers": "event_astoria.html",     # 27-20 23rd Ave, Queens, NY 11105
    "desiasian": "event_manhattan.html",      # 205 West 54th St, New York, NY 10019
}


class FakeHttp:
    """Serves fixture HTML by URL, so the fetcher never touches the network."""

    def _read(self, name):
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            return fh.read()

    def get_text(self, url, accept=None, attempts=3):
        if "/o/" in url:
            return self._read("org.html")
        for needle, fixture in EVENT_FIXTURES.items():
            if needle in url:
                return self._read(fixture)
        return ""  # unmapped detail page: no parseable event


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


# Sissy McGinty's Open Mic Night (saved 2026-11-30) is an Eventbrite RECURRING
# SERIES. Its JSON-LD startDate is the series' FIRST occurrence (2024-03-12), so the
# fetcher used to publish a 2024 event that was dropped as past and stamp the card's
# last_activity 2024 — an active pub looked dormant. The page's own
# `nextAvailableSession` (2026-12-08T19:00:00-05) is the date to publish.
def check_series():
    series_url = "https://www.eventbrite.com/e/open-mic-night-astoria-ny-tickets-841672604417"

    class SeriesHttp(FakeHttp):
        def get_text(self, url, accept=None, attempts=3):
            if "/o/" in url:
                return '<script>{"url":"%s"}</script>' % series_url
            return self._read("event_series_openmic.html")

    src = {"name": "Sissy McGinty's", "fetch": {"type": "eventbrite",
           "url": "https://www.eventbrite.com/o/sissy-mcgintys-64004214093"}}
    r = eventbrite.fetch(src, SeriesHttp())
    ev = r.events[0] if r.events else {}
    failed = 0
    failed += check("series: one event", len(r.events) == 1)
    failed += check("series: dated at its next session, not the first (2024)",
                    ev.get("date") == "2026-12-08" and ev.get("time") == "19:00")
    failed += check("series: last_activity is the next session",
                    (r.last_activity or {}).get("date") == "2026-12-08")
    failed += check("series: still links to its own page", ev.get("url") == series_url)

    # A series whose page names no upcoming session has nothing to publish: drop it
    # rather than fall back to the stale first-occurrence date.
    class EndedSeriesHttp(SeriesHttp):
        def get_text(self, url, accept=None, attempts=3):
            html = super().get_text(url, accept, attempts)
            return html.replace('"nextAvailableSession":"2026-12-08T19:00:00-05"',
                                '"nextAvailableSession":null')
    ended = eventbrite.fetch(src, EndedSeriesHttp())
    failed += check("ended series publishes nothing", not ended.events)
    failed += check("ended series is named in the note", "series" in (ended.note or ""))
    return failed


def main():
    failed = 0

    # --- unit: the ZIP gate ---
    failed += check("11105 (Astoria) accepted",
                    _in_neighborhood("The LetLove Inn, 27-20 23rd Avenue, Queens, NY 11105",
                                     NEIGHBORHOOD_ZIPS))
    failed += check("11101 (LIC) accepted",
                    _in_neighborhood("Somewhere, Long Island City, NY 11101", NEIGHBORHOOD_ZIPS))
    failed += check("11104 (Sunnyside) accepted",
                    _in_neighborhood("A Bar, Sunnyside, NY 11104", NEIGHBORHOOD_ZIPS))
    failed += check("10019 (Manhattan) rejected",
                    not _in_neighborhood("Club, 205 West 54th Street, New York, NY 10019",
                                         NEIGHBORHOOD_ZIPS))
    failed += check("11377 (Woodside) rejected",
                    not _in_neighborhood("Spot, Woodside, NY 11377", NEIGHBORHOOD_ZIPS))
    failed += check("no location rejected (fail-closed)",
                    not _in_neighborhood(None, NEIGHBORHOOD_ZIPS))

    # --- integration: org -> detail -> gated events ---
    source = {"name": "Brolly Dating", "fetch": {"type": "eventbrite", "url": ORG_URL}}
    result = eventbrite.fetch(source, FakeHttp())
    titles = [e["title"] for e in result.events]

    failed += check("exactly one in-neighborhood event kept", len(result.events) == 1)
    failed += check("kept event is the Astoria Music Lovers night",
                    titles and "Music Lovers" in titles[0])
    failed += check("Manhattan event dropped",
                    all("Desi" not in t for t in titles))
    ev = result.events[0] if result.events else {}
    failed += check("event links to its own Eventbrite page",
                    ev.get("url", "").startswith("https://www.eventbrite.com/e/music-lovers"))
    failed += check("event dated 2026-08-19 at 19:00",
                    ev.get("date") == "2026-08-19" and ev.get("time") == "19:00")
    failed += check("last_activity signal set",
                    bool(result.last_activity and result.last_activity.get("date")))

    # --- an organizer with nothing scheduled is genuine-empty, not a broken layout ---
    class EmptyOrgHttp:
        def get_text(self, url, accept=None, attempts=3):
            return '<script>{"upcomingEvents":[],"upcomingEventsTotal":0}</script>'
    empty = eventbrite.fetch(source, EmptyOrgHttp())
    failed += check("no-upcoming organizer yields no events", not empty.events)
    failed += check("no-upcoming note says so (not 'layout may have changed')",
                    "no upcoming events" in (empty.note or ""))

    # --- cancelled / postponed (2026-12-15): Eventbrite keeps the page up with a badge
    # and says so only in JSON-LD eventStatus (value seen live on Mosaic of Ideas'
    # cancelled "Candle Making": "https://schema.org/EventCancelled").
    for status, label in (("https://schema.org/EventCancelled", "cancelled"),
                          ("https:\\/\\/schema.org\\/EventCancelled", "cancelled (escaped)"),
                          ("https://schema.org/EventPostponed", "postponed")):
        class OffHttp(FakeHttp):
            def get_text(self, url, accept=None, attempts=3, _s=status):
                html = super().get_text(url, accept, attempts)
                return html.replace('"eventStatus":"https://schema.org/EventScheduled"',
                                    '"eventStatus":"%s"' % _s)
        off = eventbrite.fetch(source, OffHttp())
        failed += check(f"{label} event is dropped", not off.events)
        failed += check(f"{label} event is counted in the note",
                        "cancelled/postponed" in (off.note or ""))
    class RescheduledHttp(FakeHttp):
        def get_text(self, url, accept=None, attempts=3):
            return super().get_text(url, accept, attempts).replace(
                '"eventStatus":"https://schema.org/EventScheduled"',
                '"eventStatus":"https://schema.org/EventRescheduled"')
    failed += check("rescheduled event (new startDate) is kept",
                    len(eventbrite.fetch(source, RescheduledHttp()).events) == 1)

    class ChangedLayoutHttp:
        def get_text(self, url, accept=None, attempts=3):
            return "<html>nothing recognizable</html>"
    changed = eventbrite.fetch(source, ChangedLayoutHttp())
    failed += check("unrecognized page still flags a possible layout change",
                    "layout may have changed" in (changed.note or ""))

    failed += check_series()

    print()
    if failed:
        print(f"{failed} check(s) FAILED")
        sys.exit(1)
    print("all eventbrite checks passed")


if __name__ == "__main__":
    main()
