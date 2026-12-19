"""Regression check for the shop- and widget-based class fetchers added 2026-12-19:
eventcalendarapp, wixbookings, sqsproducts, shopify, tildastore and curiousastoria,
plus the shared `sessions.find_sessions` date reader and the `fetch.also` merge.
Run standalone (no pytest):  .venv/bin/python tests/test_shopstores.py

Offline: fixtures saved from the live sites on 2026-12-19 (trimmed) in
tests/fixtures/shopstores/, with "today" frozen to that date.

What it guards:
  * a year-less shop date resolves to the right year, and a leftover past variant
    whose weekday doesn't fit next year ("Wed 11/4") is NOT pushed a year ahead;
  * Event Calendar App: venue-local times, the `home` room blanked so the curated
    venue pins it, an off-site class keeps its own location;
  * Wix Bookings: only visible CLASS services, cancelled sessions dropped;
  * Squarespace store: one event per future Date variant, description dates need a
    clock, the gift card is excluded;
  * Shopify: the date is read from the description first and the past product is
    dropped; the display title stops at the first <br>;
  * Tilda: only timed options become events, self-guided drop-ins are skipped;
  * Curious Astoria: only the configured category, attributed to the host venue and
    linked to the host's page;
  * `also`: an extra channel's copy at the same date+minute collapses onto the primary.
"""
import html
import json
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import scrapers
from scrapers import (
    curiousastoria,
    eventcalendarapp,
    headless,
    normalize,
    shopify,
    sqsproducts,
    tildastore,
    wixbookings,
)
from scrapers.normalize import FetchResult
from scrapers.sessions import find_sessions

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "shopstores")
TODAY = date(2026, 12, 19)


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 19, 9, 0, 0)


for mod in (sqsproducts, shopify, tildastore):
    mod.date = FrozenDate
for mod in (eventcalendarapp, curiousastoria, wixbookings):
    mod.datetime = FrozenDateTime

failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
    if not cond:
        failures.append(name)


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def src(name, fetch, url=None):
    return {"name": name, "url": url or fetch.get("url"), "_community": name,
            "_category": "arts", "fetch": fetch}


class FakeHttp:
    def __init__(self, gets=None, posts=None, fail=()):
        self.gets, self.posts, self.fail = gets or {}, posts or {}, fail

    def get_text(self, url, accept=None, attempts=3):
        if any(f in url for f in self.fail):
            raise RuntimeError("429 Client Error: Too Many Requests")
        for k, v in self.gets.items():
            if k in url:
                return v
        raise AssertionError(f"unexpected GET {url}")

    def get_json(self, url):
        return json.loads(self.get_text(url))

    def get_response(self, url, accept=None):
        text = self.get_text(url)

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return json.loads(text)
        return R()

    def post_body_json(self, url, body, headers=None, attempts=3):
        for k, v in self.posts.items():
            if k in url:
                return json.loads(v)
        raise AssertionError(f"unexpected POST {url}")


def rows(result):
    return sorted((e["date"], e.get("time"), e["title"]) for e in result.events)


# --- sessions.find_sessions ---------------------------------------------------
check("numeric with weekday", find_sessions("Sat 12/19/26 12:00pm-5:00pm", TODAY)
      == [("2026-12-19", "12:00", "17:00")])
check("year-less past variant stays in its own year",
      find_sessions("Wed 11/4 6:30pm-9:30pm", TODAY) == [("2026-11-04", "18:30", "21:30")])
check("year-less January rolls into next year",
      find_sessions("Sun 1/10 11:30am-2:30pm", TODAY)[0][0] == "2027-01-10")
check("named date with ordinal + 'at 5pm'",
      find_sessions("Saturday December 19th, 2026 at 5pm", TODAY) == [("2026-12-19", "17:00", None)])
check("short meridiem '1p-4p'",
      find_sessions("Saturday Dec 12 1p-4p", TODAY) == [("2026-12-12", "13:00", "16:00")])
check("date without a clock has no time",
      find_sessions("Sat Jan 2, 2027", TODAY) == [("2027-01-02", None, None)])

# --- eventcalendarapp ---------------------------------------------------------
eca = src("Astor Apiaries", {"type": "eventcalendarapp", "url": "https://astorapiaries.com/pages/events",
                             "calendar_id": 14892, "widget": "w", "home": "Honey House"})
r = eventcalendarapp.fetch(eca, FakeHttp(gets={"eventcalendarapp.com/events": read("eventcalendarapp.json")}))
ev = {e["title"]: e for e in r.events}
check("eca: all 7 upcoming events", len(r.events) == 7, str(len(r.events)))
tasting = ev.get("Honey Tasting Class - 12/21/2026", {})
check("eca: local start/end", (tasting.get("date"), tasting.get("time"), tasting.get("end"))
      == ("2026-12-21", "19:15", "20:30"), str(tasting))
check("eca: home room blanked for the venue pin", tasting.get("location") is None)
check("eca: off-site keeps its location",
      ev.get("2027 Urban Beekeeping Academy", {}).get("location") == "Sky Farm LIC")
check("eca: links the venue's own product page",
      tasting.get("url", "").startswith("https://astorapiaries.com/products/"))

eca_x = dict(eca, fetch=dict(eca["fetch"], exclude_titles=["Beekeeping Course", "Beekeeping Academy"]))
r = eventcalendarapp.fetch(eca_x, FakeHttp(gets={"eventcalendarapp.com/events": read("eventcalendarapp.json")}))
check("eca: enrolled programs excluded", len(r.events) == 5 and "dropped 2" in (r.note or ""), r.note)

# --- wixbookings --------------------------------------------------------------
wix = src("Astoria Art Center", {"type": "wixbookings", "url": "https://www.astoriaart.com/"})
tok = json.dumps({"apps": {wixbookings.BOOKINGS_APP: {"instance": "tok"}}})
r = wixbookings.fetch(wix, FakeHttp(gets={"access-tokens": tok},
                                    posts={"services/query": read("wix_services.json"),
                                           "events/query": read("wix_events.json")}))
check("wix: two public class sessions", rows(r) == [
    ("2026-12-19", "11:00", "Third Saturday Figure Drawing"),
    ("2026-12-20", "12:00", "Paint Your Own Wooden Ornament")], str(rows(r)))
check("wix: links the service page", any(e["url"].endswith("/service-page/paint-your-own-wooden-ornament")
                                         for e in r.events))
check("wix: hidden course + cancelled session skipped", "skipped 2" in (r.note or ""), r.note)

# --- sqsproducts --------------------------------------------------------------
sq = src("Home Ec NYC", {"type": "sqsproducts", "url": "https://www.homeecnyc.com/workshopsevents",
                         "exclude_titles": ["gift card"]})
r = sqsproducts.fetch(sq, FakeHttp(gets={"workshopsevents": read("sqsproducts.json")}))
got = rows(r)
check("sqs: variant + description sessions", ("2026-12-19", "12:00", "BYOP  (bring your own project baby!)".replace("  ", " ")) in got
      and ("2026-12-20", "15:30", "Alterations - Jean Hem Magic") in got
      and ("2026-12-21", "18:30", "Sewing 101 - Reversible Tote") in got, str(got))
check("sqs: no past variant pushed a year ahead", all(d < "2027-06-01" for d, _, _ in got), str(got))
check("sqs: gift card excluded", "exclude_titles dropped 1" in (r.note or ""), r.note)

# --- shopify (plain HTTP refused -> headless fallback) -------------------------
sh = src("Château le Woof", {"type": "shopify", "url": "https://www.chateaulewoof.com/collections/upcoming-events"})
# Chromium shows a JSON response HTML-escaped inside a <pre>, so the "<br />" in a
# title survives as text there; mirror that.
headless.render_html = lambda url, **kw: ("<html><body><pre>" + html.escape(read("shopify.json"))
                                          + "</pre></body></html>")
r = shopify.fetch(sh, FakeHttp(fail=("chateaulewoof",)))
check("shopify: one upcoming event via headless", rows(r) == [("2026-12-19", "17:00", "Paint Your Pet")],
      str(rows(r)))
check("shopify: note says headless", "via headless" in (r.note or ""), r.note)

# --- tildastore ---------------------------------------------------------------
headless.render_html = lambda url, **kw: read("tilda.html")
ti = src("Mosaic of Ideas", {"type": "tildastore", "url": "https://www.mosaicofideas.com/class-tickets"})
r = tildastore.fetch(ti, FakeHttp())
titles = {t for _, _, t in rows(r)}
check("tilda: instructor-led classes kept", {"Candle Making", "Junk Journal with Summer",
                                             "Paint and Sip: Nature Landscapes"} <= titles, str(titles))
check("tilda: self-guided + untimed drop-ins skipped",
      not titles & {"Textured Art", "Beaded Bracelets and Earrings", "Weekend Soap Making: Self-Guided"},
      str(titles))
check("tilda: past sessions dropped", all(d >= "2026-12-19" for d, _, _ in rows(r)))
check("tilda: links the product's record anchor",
      all("#rec" in e["url"] for e in r.events))

# --- also merge ---------------------------------------------------------------
primary = FetchResult(events=[normalize.make_event(ti, title="Candle Making", date_="2026-12-20",
                                                   time="15:00")])


class Extra:
    @staticmethod
    def fetch(source, http):
        return FetchResult(events=[
            normalize.make_event(source, title="Candle Making (Eventbrite)", date_="2026-12-20", time="15:00"),
            normalize.make_event(source, title="Collage Pigeons", date_="2027-01-03", time="19:00")])


scrapers.FETCHERS["_extra"] = Extra
merged = scrapers._merge_also(dict(ti, fetch={"type": "tildastore", "also": [{"type": "_extra"}]}),
                              FakeHttp(), primary)
check("also: same-minute copy collapses, new class added",
      rows(merged) == [("2026-12-20", "15:00", "Candle Making"), ("2027-01-03", "19:00", "Collage Pigeons")],
      str(rows(merged)))

# --- curiousastoria -----------------------------------------------------------
ca = src("Curious Astoria", {"type": "curiousastoria", "url": "https://curiousastoria.com/more-this-month",
                             "categories": ["make"]})
r = curiousastoria.fetch(ca, FakeHttp(gets={"curiousastoria.com": read("curious.html")}))
check("curious: only Make picks", len(r.events) == 6 and "2 outside" in (r.note or ""), r.note)
ev = {e["title"]: e for e in r.events}
fig = ev.get("Third Saturday Figure Drawing", {})
check("curious: attributed to the host venue", fig.get("community") == "Astoria Art Center", str(fig))
check("curious: links the host's own page", fig.get("url", "").startswith("https://www.astoriaart.com/"))
check("curious: geocodable location from the calendar link", "Ditmars" in (fig.get("location") or ""))

check("curious: carries curator provenance", fig.get("_ig_source") == "curiousastoria")
pick = normalize.make_event(ca, title="Glycerin Soap Making", date_="2026-12-19", time="15:00")
pick.update(community="Mosaic of Ideas", _ig_source="curiousastoria")
host = normalize.make_event(ti, title="Weekend Soap Making: Self-Guided", date_="2026-12-19", time="15:00")
kept = normalize.prefer_primary_over_curator([pick, host], ["curiousastoria"])
check("curious: host's own copy beats the renamed pick", kept == [host], str([e["title"] for e in kept]))

print()
if failures:
    print(f"{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("all passed")
