"""Regression check for the generic `rendered` fetcher's `exclude_titles` option
(scrapers/rendered.py). Run standalone (no pytest):  .venv/bin/python tests/test_rendered.py

Offline: the headless render is stubbed with a small HTML list shaped like the
Noguchi Museum calendar, which mixes its Zoom-only drawing class in with in-person
programs. Verifies the excluded title is dropped (case-insensitively), the rest
survive, the count lands in the note, and omitting the option filters nothing.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import headless, rendered

PAGE = """<html><body>
<div class="ev"><h3><a href="/e/1">Gallery Talk: Akari</a></h3><span class="d">October 18, 2026 2:00 pm</span></div>
<div class="ev"><h3><a href="/e/2">Drawing from a Distance</a></h3><span class="d">October 19, 2026 7:30 pm</span></div>
<div class="ev"><h3><a href="/e/3">Family Day</a></h3><span class="d">October 24, 2026 11:00 am</span></div>
</body></html>"""


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def source(**extra):
    return {"name": "The Noguchi Museum", "_community": "The Noguchi Museum",
            "_category": "arts",
            "fetch": {"type": "rendered", "url": "https://www.noguchi.org/museum/calendar/",
                      "item": ".ev", "title": "h3", "date": ".d", "time": ".d",
                      "link": "h3 a", **extra}}


# betterastoria.com (a WordPress site with no pretty permalinks): the events listing
# is only reachable as `/?page_id=23` and its cards carry no per-event anchor, so
# every event links to the listing. Stripping the whole query sent those links to
# the bare home page. Only tracking parameters may be dropped.
QUERY_PAGE = """<html><body>
<div class="kv-ee-row kv-ee-event"><div class="kv-ee-date-content">2 Dec. 2026</div>
<div class="kv-ee-venue">Guest Speaker: Nicole Garcia</div></div>
<div class="kv-ee-row kv-ee-event"><div class="kv-ee-date-content">6 Jan. 2027</div>
<div class="kv-ee-venue"><a href="/?p=99&amp;utm_source=fb&amp;fbclid=abc">Guest Speaker: TBA</a></div></div>
</body></html>"""


def check_query_links():
    headless.render_html = lambda url, **kw: QUERY_PAGE
    src = {"name": "Astoria Homeowners, Tenants & Business Civic Association",
           "_community": "Astoria Homeowners, Tenants & Business Civic Association",
           "_category": "civic",
           "fetch": {"type": "rendered", "url": "https://betterastoria.com/?page_id=23",
                     "item": ".kv-ee-row.kv-ee-event", "title": ".kv-ee-venue",
                     "date": ".kv-ee-date-content"}}
    r = rendered.fetch(src, None)
    by_date = {e["date"]: e for e in r.events}
    failed = 0
    failed += check("query listing: both cards parsed", sorted(by_date) == ["2026-12-02", "2027-01-06"])
    dec = by_date.get("2026-12-02", {})
    failed += check("anchorless card keeps the listing's ?page_id",
                    dec.get("url") == "https://betterastoria.com/?page_id=23"
                    and dec.get("source_url") == "https://betterastoria.com/?page_id=23")
    jan = by_date.get("2027-01-06", {})
    failed += check("tracking params dropped, meaningful query kept",
                    jan.get("url") == "https://betterastoria.com/?p=99")
    failed += check("clean_url leaves a plain URL alone",
                    rendered.clean_url("https://x.org/e/1") == "https://x.org/e/1")
    failed += check("clean_url drops a query of only tracking params",
                    rendered.clean_url("https://x.org/e/1?utm_medium=a&gclid=b") == "https://x.org/e/1")
    return failed


def main():
    headless.render_html = lambda url, **kw: PAGE  # fetch() imports it at call time
    failed = 0

    r = rendered.fetch(source(exclude_titles=["drawing FROM a distance"]), None)
    titles = [e["title"] for e in r.events]
    failed += check("excluded title dropped (case-insensitive)",
                    "Drawing from a Distance" not in titles)
    failed += check("other programs kept", titles == ["Gallery Talk: Akari", "Family Day"])
    failed += check("times still parsed", r.events and r.events[0]["time"] == "14:00")
    failed += check("dropped count in the note",
                    r.note == "exclude_titles dropped 1 listing(s)")

    plain = rendered.fetch(source(), None)
    failed += check("no exclude_titles -> nothing filtered", len(plain.events) == 3)
    failed += check("no exclude_titles -> no note", plain.note is None)

    failed += check_query_links()

    headless.render_html = lambda url, **kw: PAGE
    fixed = rendered.fetch(source(title_fixed="General meeting"), None)
    failed += check("title_fixed replaces every scraped title",
                    [e["title"] for e in fixed.events] == ["General meeting"] * 3)

    print(f"\n{'ALL PASS' if not failed else f'{failed} FAILED'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
