"""Regression check for the Wix Events fetcher (scrapers/wixevents.py).
Run standalone (no pytest):  .venv/bin/python tests/test_wixevents.py

Offline: the list render and every detail fetch are stubbed with inline HTML, so
this never touches the network.

What it guards is the link the APP shows. Wix's per-event JSON-LD usually omits
`url`, and make_event then falls back to the source's site ROOT — so all three of
The Rabbit Hole's watch parties shipped pointing at therabbithole.nyc, a homepage
with no event on it (check-links flags this as "bare-domain"). The fetcher now
fills `url` from the detail page it already fetched, but only when the JSON-LD
gave it nothing better, so a real canonical url still wins.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import headless, wixevents

ROOT = "https://www.therabbithole.nyc"
LIST_URL = f"{ROOT}/events"
NO_URL_DETAIL = f"{ROOT}/event-details/ufc-fight-night-hooker-vs-parnasse"
CANONICAL_DETAIL = f"{ROOT}/event-details/boxing-garcia-vs-benn"
CANONICAL_URL = "https://tickets.example.com/garcia-vs-benn"

SOURCE = {"name": "The Rabbit Hole", "url": f"{ROOT}/",
          "fetch": {"type": "wixevents", "url": LIST_URL}}

LIST_HTML = f"""<html><body>
  <a href="{NO_URL_DETAIL}?ref=widget">UFC Fight Night</a>
  <a href="{CANONICAL_DETAIL}">Garcia vs. Benn</a>
  <a href="{ROOT}/about">About</a>
</body></html>"""


def _detail(name, start, url_field=None):
    """A detail page carrying one schema.org Event, optionally with a `url`."""
    url_line = f'"url": "{url_field}",' if url_field else ""
    return f"""<html><head><script type="application/ld+json">
    {{"@context":"https://schema.org","@type":"Event","name":"{name}",
      {url_line}
      "startDate":"{start}",
      "location":{{"@type":"Place","name":"The Rabbit Hole",
                   "address":{{"streetAddress":"38-04 Broadway",
                               "addressLocality":"Astoria"}}}}}}
    </script></head><body></body></html>"""


DETAILS = {
    NO_URL_DETAIL: _detail("UFC Fight Night in Paris | Hooker vs. Parnasse",
                           "2036-09-05T12:00:00-04:00"),
    CANONICAL_DETAIL: _detail("Ryan Garcia vs. Conor Benn", "2036-09-12T23:00:00-04:00",
                              url_field=CANONICAL_URL),
}


class FakeHttp:
    def get_text(self, url, accept=None, attempts=3):
        return DETAILS.get(url, "")


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    return 0 if cond else 1


def main():
    failed = 0
    headless.render_html = lambda url, **kw: LIST_HTML  # no browser, no network

    res = wixevents.fetch(SOURCE, FakeHttp())
    evs = {e["title"].split(" |")[0]: e for e in res.events}
    failed += check("both detail pages parsed", len(res.events) == 2)

    ufc = evs.get("UFC Fight Night in Paris")
    failed += check("JSON-LD without `url` links to its own detail page, not the site root",
                    ufc and ufc["url"] == NO_URL_DETAIL)
    failed += check("...and that url is NOT the bare domain",
                    ufc and ufc["url"].rstrip("/") != ROOT)
    failed += check("source_url still points at the detail page (provenance)",
                    ufc and ufc["source_url"] == NO_URL_DETAIL)

    benn = evs.get("Ryan Garcia vs. Conor Benn")
    failed += check("a real canonical url in the JSON-LD is preserved, not overwritten",
                    benn and benn["url"] == CANONICAL_URL)

    # The query string is stripped when collecting links, so the detail fetch and the
    # url we publish both use the clean form.
    failed += check("detail links are collected without their query string",
                    all("?" not in e["url"] for e in res.events))
    failed += check("the non-event link on the list is ignored",
                    all("/about" not in e["url"] for e in res.events))

    # An EXTERNALLY-registered event (Luma) has no /event-details/ page: the list
    # links straight off-site, so only the embedded warmup JSON describes it.
    # Raising Astoria's October list was exactly this and read as a broken parser.
    warm = {"appsWarmupData": {"x": {"events": {"events": [
        {"id": "1", "title": "Storytime For A Just And Joyful World",
         "slug": "storytime-for-a-just-and-joyful-world",
         "scheduling": {"config": {"scheduleTbd": False,
                                   "startDate": "2036-10-18T20:00:00.000Z",
                                   "endDate": "2036-10-18T21:30:00.000Z",
                                   "endDateHidden": False}},
         "location": {"name": "The Ditty",
                      "address": "35-03 Ditmars Blvd, Astoria, NY 11105, USA"},
         "registration": {"type": 3, "external": {"registration": "https://luma.com/m5h74qov"}}},
        {"id": "2", "title": "Date TBD Picnic", "slug": "picnic",
         "scheduling": {"config": {"scheduleTbd": True}}, "location": {},
         "registration": {}},
        # also listed via its detail page above — must not double up
        {"id": "3", "title": "Ryan Garcia vs. Conor Benn", "slug": "boxing-garcia-vs-benn",
         "scheduling": {"config": {"startDate": "2036-09-13T03:00:00.000Z"}},
         "location": {"name": "The Rabbit Hole"}, "registration": {}},
    ]}}}}
    import json
    warm_html = (LIST_HTML.replace("</body>", "")
                 + f'<script type="application/json" id="wix-warmup-data">{json.dumps(warm)}</script>'
                 + "</body></html>")
    headless.render_html = lambda url, **kw: warm_html
    res = wixevents.fetch(SOURCE, FakeHttp())
    ext = [e for e in res.events if e["title"].startswith("Storytime")]
    failed += check("external-registration event is read from warmup data", len(ext) == 1)
    st = ext[0] if ext else {}
    failed += check("...at its Eastern date/time (UTC 20:00 -> 16:00)",
                    st.get("date") == "2036-10-18" and st.get("time") == "16:00"
                    and st.get("end") == "17:30")
    failed += check("...linking the external registration page",
                    st.get("url") == "https://luma.com/m5h74qov")
    failed += check("...with the venue + address as location",
                    st.get("location") == "The Ditty, 35-03 Ditmars Blvd, Astoria, NY 11105, USA")
    failed += check("a schedule-TBD event is skipped",
                    not any("TBD" in e["title"] for e in res.events))
    failed += check("an event already harvested from its detail page is not duplicated",
                    sum(1 for e in res.events if "Garcia" in e["title"]) == 1)

    headless.render_html = lambda url, **kw: LIST_HTML
    excl = dict(SOURCE, fetch=dict(SOURCE["fetch"], exclude_titles=["ufc fight"]))
    res = wixevents.fetch(excl, FakeHttp())
    failed += check("exclude_titles drops a matching listing (case-insensitive)",
                    not any("UFC" in e["title"] for e in res.events)
                    and any("Garcia" in e["title"] for e in res.events))
    failed += check("...and says so in the note", "exclude_titles dropped 1" in (res.note or ""))

    headless.render_html = lambda url, **kw: "<html><body></body></html>"
    res = wixevents.fetch(SOURCE, FakeHttp())
    failed += check("no links and no warmup data -> empty with a note",
                    not res.events and "widget layout" in (res.note or ""))

    print("\n" + ("all wixevents tests passed" if not failed else f"{failed} FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
