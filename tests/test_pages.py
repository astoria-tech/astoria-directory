"""Regression tests for the generated landing pages (src/pagegen/).
Run: .venv/bin/python tests/test_pages.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from pagegen.slugs import event_slug, slugify, venue_slug


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


# --- slugify ---------------------------------------------------------------
check("lowercases and hyphenates", slugify("Old News: LIVE!") == "old-news-live")
check("collapses runs and trims", slugify("  A  &  B  ") == "a-b")
check("strips accents to ascii", slugify("Café Niños") == "cafe-ninos")
check("emoji-only yields empty", slugify("🎭🎪") == "")
check("truncates on a hyphen boundary",
      len(slugify("word " * 40, maxlen=20)) <= 20)
check("truncation does not end in a hyphen",
      not slugify("word " * 40, maxlen=20).endswith("-"))

# --- venue_slug ------------------------------------------------------------
check("venue slug basic", venue_slug("Grove34") == "grove34")
check("venue slug spaces", venue_slug("Museum of the Moving Image")
      == "museum-of-the-moving-image")
check("unusable venue name falls back", venue_slug("🎭") == "venue")

# --- event_slug ------------------------------------------------------------
ev = {"date": "2026-07-24", "community": "Grove34", "title": "Old News LIVE"}
check("event slug is date-venue-title",
      event_slug(ev) == "2026-07-24-grove34-old-news-live")
check("same venue+date, different titles differ",
      event_slug(ev) != event_slug({**ev, "title": "Cuppa Jokes"}))
check("same event on another date differs",
      event_slug(ev) != event_slug({**ev, "date": "2026-07-31"}))
check("untitled event still yields a slug",
      event_slug({"date": "2026-07-24", "community": "Grove34", "title": "🎭"})
      == "2026-07-24-grove34-event")

# --- rendering -------------------------------------------------------------
import json as _json
import re as _re

from pagegen.render import (
    META_PREFIX,
    PASSED_MARKER,
    browse_page,
    describe_rule,
    escape_html,
    event_page,
    iso_start,
    list_page,
    maps_link,
    passed_stub,
    read_meta,
    venue_page,
)

SITE = {"base_url": "https://calendar.astoria.app", "indexable": True}
DEV = {"base_url": "https://calendar.ubbe.nyc", "indexable": False}
EV = {
    "date": "2026-07-24", "time": "19:30", "title": "Old News LIVE",
    "community": "Grove34", "category": "arts",
    "url": "https://grove34.com/shows/old-news-jul24",
    "location": "Grove34, 31-83 34th St, Astoria",
    "lat": 40.76107, "lng": -73.922566,
}


def jsonld(html):
    """Every JSON-LD block on a page, parsed."""
    return [_json.loads(m) for m in _re.findall(
        r'<script type="application/ld\+json">(.*?)</script>', html, _re.S)]


page = event_page(EV, SITE, [EV], "20260724b")
check("event page shows the title", "Old News LIVE" in page)
check("event page links the authoritative source",
      'href="https://grove34.com/shows/old-news-jul24"' in page)
check("event page canonical is absolute + correct",
      '<link rel="canonical" href="https://calendar.astoria.app/e/'
      '2026-07-24-grove34-old-news-live">' in page)
_og_title = _re.search(r'<meta property="og:title" content="([^"]*)">', page)
check("event page og:title is page-specific",
      _og_title is not None and "Old News LIVE" in _og_title.group(1))

ld = jsonld(page)
check("event page has exactly one JSON-LD block", len(ld) == 1)
check("JSON-LD is an Event", ld[0]["@type"] == "Event")
check("JSON-LD name matches", ld[0]["name"] == "Old News LIVE")
check("JSON-LD startDate carries the Eastern offset",
      ld[0]["startDate"] == "2026-07-24T19:30:00-04:00")
check("JSON-LD location is a Place", ld[0]["location"]["@type"] == "Place")

check("indexable page has no robots noindex", "noindex" not in page)
check("non-indexable page is noindex",
      "noindex" in event_page(EV, DEV, [EV], "20260724b"))

# escaping: a title with markup must not break out
nasty = {**EV, "title": 'A <script>alert("x")</script> & B'}
np = event_page(nasty, SITE, [nasty], "v")
check("title markup is escaped in HTML", "<script>alert" not in np)
check("JSON-LD still parses with a nasty title", len(jsonld(np)) == 1)

# iso_start
check("iso_start with time", iso_start(EV) == "2026-07-24T19:30:00-04:00")
check("iso_start without time is date-only",
      iso_start({"date": "2026-07-24"}) == "2026-07-24")
check("iso_start in winter uses EST",
      iso_start({"date": "2026-01-10", "time": "20:00"})
      == "2026-01-10T20:00:00-05:00")
check("iso_start with no date is None", iso_start({}) is None)

# venue page, incl. recurring rules described rather than expanded
RULE = {"title": "Trivia Night", "time": "20:00", "community": "The Bonnie",
        "recurring": {"freq": "weekly", "byday": "Tue"}}
vp = venue_page("Grove34", {"name": "Grove34", "description": "Comedy club.",
                            "url": "https://grove34.com/"},
                [EV], [RULE], SITE, "v")
check("venue page lists its event", "Old News LIVE" in vp)
check("venue page describes a recurring rule", "Trivia Night" in vp
      and "Tuesday" in vp)
check("venue page canonical", "/venue/grove34" in vp)
check("venue page has JSON-LD", len(jsonld(vp)) >= 1)

lp = list_page("this-weekend", "This weekend in Astoria", "Fri-Sun.", [EV],
               SITE, "v")
check("list page renders heading", "This weekend in Astoria" in lp)
check("list page canonical", "/this-weekend" in lp)

bp = browse_page([("Grove34", "grove34", 3)], SITE, "v")
check("browse page links venue pages", 'href="/venue/grove34"' in bp)

# passed stub
meta = {"date": "2026-07-01", "community": "Grove34", "title": "Old News LIVE"}
stub = passed_stub(meta, SITE, "v")
check("stub says the event passed", "has passed" in stub.lower())
check("stub is noindex", "noindex" in stub)
check("stub carries the passed marker", PASSED_MARKER in stub)
check("stub links the venue page", '/venue/grove34' in stub)

# metadata round-trip (expiry reads this back off disk)
check("meta round-trips out of a rendered page",
      read_meta(page) == {"date": "2026-07-24", "community": "Grove34",
                          "title": "Old News LIVE"})
check("read_meta on markerless html is empty", read_meta("<html></html>") == {})

# --- regression: HTML-comment breakout via "-->" in a title ---------------
comment_breaker = {**EV, "title": "Yoga --> Free class"}
cbp = event_page(comment_breaker, SITE, [comment_breaker], "v")
# If "-->" inside the title terminated the comment early, the text right
# after that premature close would be leaked raw JSON/text (e.g. ' Free
# class"}-->...'), not the start of the next HTML tag. With the fix the
# comment only closes once, right after its JSON, so what follows is markup.
_tail = cbp.split(META_PREFIX, 1)[1].split("-->", 1)[1]
check("--> in title does not terminate the meta comment early",
      _tail.lstrip().startswith("<"))
check("meta comment is still well-formed (single close after the JSON)",
      _re.search(r'<!--astoria-meta \{.*?\}-->', cbp, _re.S) is not None)
check("read_meta recovers the exact original title despite --> in it",
      read_meta(cbp).get("title") == "Yoga --> Free class")

# --- regression: maps_link with no lat/lng must percent-encode, not just
# HTML-escape, the query (a bare escape_html() double-encodes "&" and leaves "#"
# untouched, truncating the URL at a fragment) ------------------------------
no_coords = {**EV, "location": "Cafe & Bar, 12 St #2"}
del no_coords["lat"]
del no_coords["lng"]
ml = maps_link(no_coords)
check("maps_link percent-encodes an ampersand in the query",
      "query=Cafe%20%26%20Bar" in ml)
check("maps_link percent-encodes a hash so it can't start a URL fragment",
      "%232" in ml and "#2" not in ml.split("?query=", 1)[1])
check("maps_link output contains no literal HTML-escaped entities",
      "&amp;" not in ml)
ncp = event_page(no_coords, SITE, [no_coords], "v")
check("event page with no lat/lng renders a working (non-fragment-truncated) maps link",
      f'href="{escape_html(ml)}"' in ncp)

# --- regression: describe_rule keeps nth on monthly rules ------------------
monthly_first = {"recurring": {"freq": "monthly", "byday": "Wed", "nth": 1},
                 "time": "18:00"}
check("monthly rule with nth=1 reads 'the first Wednesday'",
      describe_rule(monthly_first) == "the first Wednesday, 6:00 PM")

monthly_last = {"recurring": {"freq": "monthly", "byday": "Wed", "nth": -1},
                "time": "18:00"}
check("monthly rule with nth=-1 reads 'the last Wednesday'",
      describe_rule(monthly_last) == "the last Wednesday, 6:00 PM")

weekly_unchanged = {"recurring": {"freq": "weekly", "byday": "Tue"},
                    "time": "20:00"}
check("weekly rule rendering is unchanged by the nth fix",
      describe_rule(weekly_unchanged) == "every Tuesday, 8:00 PM")

# --- generation ------------------------------------------------------------
import datetime as _dt
import tempfile

from pagegen.generate import asset_version, generate, load_site, weekend_range

TODAY = _dt.date(2026, 7, 24)          # a Friday

check("weekend from Monday is the coming Fri-Sun",
      weekend_range(_dt.date(2026, 7, 20)) == (_dt.date(2026, 7, 24),
                                               _dt.date(2026, 7, 26)))
check("weekend from Friday starts today",
      weekend_range(TODAY) == (TODAY, _dt.date(2026, 7, 26)))
check("weekend from Sunday is just today",
      weekend_range(_dt.date(2026, 7, 26)) == (_dt.date(2026, 7, 26),
                                               _dt.date(2026, 7, 26)))

ARTIFACT = {
    "events": [
        EV,
        {**EV, "date": "2026-07-26", "title": "Cuppa Jokes"},
        {"date": "2026-07-25", "title": "Yoga", "community": "Socrates",
         "url": "https://example.org/yoga"},
        RULE,                                    # recurring, no date
        {**EV, "date": "2026-07-01", "title": "Long Gone"},   # past
    ],
    "categories": [{"id": "arts", "name": "Arts", "communities": [
        {"name": "Grove34", "description": "Comedy club.",
         "url": "https://grove34.com/"},
        {"name": "Socrates", "description": "Park."},
        {"name": "The Bonnie", "description": "Bar."},
        {"name": "Nothing Here", "description": "No events."},
    ]}],
}


def setup_env(tmp, indexable=True):
    """A throwaway dist-shaped dir: site.json + web/index.html next to pages/."""
    web = os.path.join(tmp, "web")
    os.makedirs(web, exist_ok=True)
    with open(os.path.join(web, "index.html"), "w") as fh:
        fh.write('<link rel="stylesheet" href="style.css?v=20260724b" />')
    with open(os.path.join(tmp, "site.json"), "w") as fh:
        _json.dump({"base_url": "https://calendar.astoria.app",
                    "indexable": indexable}, fh)
    return web, os.path.join(tmp, "pages")


with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp)
    counts = generate(ARTIFACT, TODAY, pages, web)
    check("event pages written for future dated events only",
          counts["events"] == 3)
    check("event page landed at slug/index.html",
          os.path.isfile(os.path.join(
              pages, "e", "2026-07-24-grove34-old-news-live", "index.html")))
    check("venue page for a venue with events",
          os.path.isfile(os.path.join(pages, "venue", "grove34", "index.html")))
    check("venue page for a rules-only venue",
          os.path.isfile(os.path.join(pages, "venue", "the-bonnie", "index.html")))
    check("NO venue page for a venue with nothing",
          not os.path.exists(os.path.join(pages, "venue", "nothing-here")))
    check("fixed pages exist", all(os.path.isfile(os.path.join(pages, p, "index.html"))
                                   for p in ("today", "this-weekend", "browse")))
    check("sitemap written", os.path.isfile(os.path.join(pages, "sitemap.xml")))
    sm = open(os.path.join(pages, "sitemap.xml")).read()
    check("sitemap lists the venue page", "/venue/grove34" in sm)
    check("sitemap omits past events", "2026-07-01" not in sm)
    check("indexable robots allows and points at the sitemap",
          "Sitemap:" in open(os.path.join(pages, "robots.txt")).read())

    # expiry: re-run as if a week has passed
    later = _dt.date(2026, 7, 31)
    c2 = generate(ARTIFACT, later, pages, web)
    stub_path = os.path.join(pages, "e", "2026-07-24-grove34-old-news-live",
                             "index.html")
    stub = open(stub_path).read()
    check("past page rewritten to a stub", "has passed" in stub.lower())
    check("stub is noindex", "noindex" in stub)
    check("expiry counted it", c2["expired"] >= 1)
    check("expiry is idempotent", generate(ARTIFACT, later, pages, web)["expired"] == 0)
    check("previously-shared page still exists (never wiped)",
          os.path.isfile(stub_path))

# dev-style env: not indexable
with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp, indexable=False)
    generate(ARTIFACT, TODAY, pages, web)
    check("non-indexable env disallows all crawlers",
          open(os.path.join(pages, "robots.txt")).read().strip()
          == "User-agent: *\nDisallow: /")
    check("non-indexable env marks pages noindex",
          "noindex" in open(os.path.join(pages, "browse", "index.html")).read())

# site.json loading
with tempfile.TemporaryDirectory() as tmp:
    check("missing site.json defaults to not-indexable",
          load_site(tmp) == {"base_url": "", "indexable": False})
    with open(os.path.join(tmp, "site.json"), "w") as fh:
        fh.write('{"base_url": "https://x.test", "indexable": true}')
    check("site.json is read", load_site(tmp)["base_url"] == "https://x.test")
    with open(os.path.join(tmp, "site.json"), "w") as fh:
        fh.write("{ not json")
    check("unparseable site.json defaults to not-indexable",
          load_site(tmp)["indexable"] is False)

check("asset_version reads the ?v= token", asset_version(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "web")) != "")

# --- regression: load_site handles non-dict JSON ----
with tempfile.TemporaryDirectory() as tmp:
    with open(os.path.join(tmp, "site.json"), "w") as fh:
        fh.write("[1, 2, 3]")
    check("site.json with top-level array defaults to not-indexable",
          load_site(tmp) == {"base_url": "", "indexable": False})

# --- regression: expire_past skips unparseable directory names ----
with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp)
    # Create a past event with a valid slug that will be expired
    past_slug = "2026-07-01-grove34-old-news"
    os.makedirs(os.path.join(pages, "e", past_slug), exist_ok=True)
    with open(os.path.join(pages, "e", past_slug, "index.html"), "w") as fh:
        fh.write(event_page(EV, SITE, [EV], "v").replace("2026-07-24", "2026-07-01"))
    # Create an entry with an unparseable date (single-digit month/day, lexically before stamp)
    # so only the regex guard can skip it, exercising that guard specifically
    unparseable_slug = "1999-1-1-xx"
    os.makedirs(os.path.join(pages, "e", unparseable_slug), exist_ok=True)
    unparseable_path = os.path.join(pages, "e", unparseable_slug, "index.html")
    # Real page content: if the regex guard were removed, this would be read and rewritten
    meta_json = _json.dumps({"date": "1999-01-01", "community": "TestVenue", "title": "Old Event"})
    original_unparseable_content = f'<html><!--astoria-meta {meta_json}--><body>Old event page</body></html>'
    with open(unparseable_path, "w") as fh:
        fh.write(original_unparseable_content)
    # Run expire_past on a future date
    from pagegen.generate import expire_past
    later = _dt.date(2026, 7, 31)
    site = load_site(os.path.dirname(pages))
    asset_v = asset_version(web)
    expired = expire_past(pages, later, site, asset_v)
    check("expire_past skips unparseable date in directory names",
          expired >= 1)
    check("unparseable directory entry still exists after expire_past",
          os.path.isdir(os.path.join(pages, "e", unparseable_slug)))
    # The critical assertion: verify the regex guard skipped this directory by checking
    # the content was NOT rewritten (if the guard were removed, it would be converted to a stub)
    with open(unparseable_path) as fh:
        unparseable_content_after = fh.read()
    check("unparseable directory content was not rewritten (regex guard exercised)",
          unparseable_content_after == original_unparseable_content)

# --- regression: expire_past skips pages with missing index.html ----
with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp)
    # Create a past event with a valid slug
    past_slug = "2026-07-01-grove34-old-news"
    os.makedirs(os.path.join(pages, "e", past_slug), exist_ok=True)
    with open(os.path.join(pages, "e", past_slug, "index.html"), "w") as fh:
        fh.write(event_page(EV, SITE, [EV], "v").replace("2026-07-24", "2026-07-01"))
    # Create another past entry with no index.html
    missing_slug = "2026-07-02-socrates-yoga"
    os.makedirs(os.path.join(pages, "e", missing_slug), exist_ok=True)
    # Run expire_past
    from pagegen.generate import expire_past
    later = _dt.date(2026, 7, 31)
    site = load_site(os.path.dirname(pages))
    asset_v = asset_version(web)
    expired = expire_past(pages, later, site, asset_v)
    check("expire_past skips past pages with missing index.html",
          expired >= 1)
    check("missing index.html directory still exists after expire_past",
          os.path.isdir(os.path.join(pages, "e", missing_slug)))

from scrapers.util import safe_href

# --- regression: unsafe URL schemes (javascript:/data:/etc.) never become an
# href — a scraped event `url` is untrusted input, and rendering it as a live
# link is stored XSS served from our own domain (finding 1) ------------------
check("safe_href allows plain http/https", safe_href("https://x.test/a") == "https://x.test/a"
      and safe_href("http://x.test/a") == "http://x.test/a")
check("safe_href allows mailto", safe_href("mailto:a@x.test") == "mailto:a@x.test")
check("safe_href upgrades protocol-relative to https",
      safe_href("//x.test/a") == "https://x.test/a")
check("safe_href allows a site-relative path", safe_href("/venue/x") == "/venue/x")
check("safe_href rejects javascript:", safe_href("javascript:alert(1)") == "")
check("safe_href rejects data:", safe_href("data:text/html,<script>alert(1)</script>") == "")
check("safe_href rejects an empty/missing url", safe_href("") == "" and safe_href(None) == "")
check("safe_href rejects a backslash path browsers read as //host",
      safe_href("/\\evil.test/x") == "" and safe_href("\\evil.test/x") == "")
check("safe_href rejects a scheme hidden behind case", safe_href("JavaScript:alert(1)") == "")
check("safe_href rejects vbscript:/file:", safe_href("vbscript:x") == "" and safe_href("file:///etc/passwd") == "")
check("safe_href trims surrounding whitespace", safe_href("  https://x.test/a ") == "https://x.test/a")

xss_ev = {**EV, "url": "javascript:alert(document.domain)"}
xss_page = event_page(xss_ev, SITE, [xss_ev], "v")
check("event page never emits a javascript: href even when the scraped url is one",
      "javascript:" not in xss_page)
check("event page's CTA is simply omitted (no dead/empty href) when the url is unsafe",
      "cta-btn" not in xss_page)

xss_vp = venue_page("Grove34", {"name": "Grove34", "description": "Comedy club.",
                                "url": "javascript:alert(1)"},
                    [xss_ev], [], SITE, "v")
check("venue page never emits a javascript: href, from either the own-site link "
      "or a listed event's row", "javascript:" not in xss_vp)

# --- regression: /e/ event pages must not be orphans — the row link in
# _event_li (used by venue pages, /today, /this-weekend, and the event page's
# "Also at <venue>" section) must point at our own /e/<slug> page, with the
# authoritative external link riding along as a secondary link (finding 2) --
check("venue page contains an internal /e/ link to its listed event",
      f'href="/e/{event_slug(EV)}"' in vp)
_other = {**EV, "date": "2026-07-26", "title": "Cuppa Jokes"}
_page_with_others = event_page(EV, SITE, [EV, _other], "v")
check("event page's 'Also at <venue>' section links the other event's own /e/ page",
      f'href="/e/{event_slug(_other)}"' in _page_with_others)
check("the authoritative external link still rides along as a secondary link",
      'href="https://grove34.com/shows/old-news-jul24"' in vp
      and 'rel="nofollow ugc noopener"' in vp)

# --- regression: venue pages must expire too — if a venue's events and rules
# all disappear, /venue/<slug> should become a noindex stub rather than
# lingering forever with stale listings (finding 4) --------------------------
with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp)
    generate(ARTIFACT, TODAY, pages, web)
    grove_path = os.path.join(pages, "venue", "grove34", "index.html")
    check("grove34 venue page exists while it has current events",
          os.path.isfile(grove_path))
    ARTIFACT_NO_GROVE = {
        **ARTIFACT,
        "events": [e for e in ARTIFACT["events"] if e.get("community") != "Grove34"],
    }
    c3 = generate(ARTIFACT_NO_GROVE, TODAY, pages, web)
    vstub = open(grove_path).read()
    check("venue page rewritten to a stub once it has no current events/rules",
          "nothing currently listed" in vstub.lower())
    check("venue stub is noindex", "noindex" in vstub)
    check("venue stub carries the passed marker", PASSED_MARKER in vstub)
    check("expire_venues counted the rewrite", c3["expired_venues"] >= 1)
    check("venue expiry is idempotent",
          generate(ARTIFACT_NO_GROVE, TODAY, pages, web)["expired_venues"] == 0)
    check("previously-shared venue page still exists (never wiped)",
          os.path.isfile(grove_path))

# --- regression: passed_stub's fallback canonical must point at the page's
# real on-disk slug, not a re-slugified guess that 404s, and must omit the
# venue link when the community is unknown (finding 5) -----------------------
with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp)
    legacy_slug = "2026-07-01-grove34-old-fixture"
    os.makedirs(os.path.join(pages, "e", legacy_slug), exist_ok=True)
    legacy_path = os.path.join(pages, "e", legacy_slug, "index.html")
    with open(legacy_path, "w") as fh:
        fh.write("<html><body>legacy page, no astoria-meta breadcrumb</body></html>")
    from pagegen.generate import expire_past as _expire_past
    later = _dt.date(2026, 7, 31)
    site = load_site(os.path.dirname(pages))
    asset_v = asset_version(web)
    expired = _expire_past(pages, later, site, asset_v)
    rewritten = open(legacy_path).read()
    check("a legacy page with no meta breadcrumb still gets expired",
          expired >= 1 and "has passed" in rewritten.lower())
    check("its fallback stub's canonical points at the real slug, not a 404",
          f'href="https://calendar.astoria.app/e/{legacy_slug}"' in rewritten)
    check("its fallback stub omits the broken /venue/venue link "
          "(community unknown)", "/venue/venue" not in rewritten
          and "/venue/" not in rewritten)

# --- regression: dist/<env>/pages/ must stay a SIBLING of data/, never move
# under web/ — `make build` runs `rsync --delete` over web/ on every deploy,
# which would silently destroy every previously-shared landing page URL
# (finding 8; this is the build-preservation guarantee the spec calls for,
# checked as a structural invariant rather than by actually running
# `make build`, which is slow and network-dependent) --------------------------
from scrapers import paths as _paths

check("paths.PAGES is a sibling of paths.DATA",
      os.path.dirname(os.path.abspath(_paths.PAGES))
      == os.path.dirname(os.path.abspath(_paths.DATA)))
check("paths.PAGES is NOT inside the web/ tree",
      not (os.path.abspath(_paths.PAGES) + os.sep)
      .startswith(os.path.abspath(_paths.WEB) + os.sep))

print("\nall page tests passed")

# --- 2026-09-24 SEO audit: complete cards, rich-result fields, honest lastmod,
# and no live pages for events that left the calendar -----------------------
from pagegen.render import iso_end


def _meta_content(html, attr, key):
    m = _re.search(r'<meta %s="%s" content="([^"]*)">' % (attr, _re.escape(key)), html)
    return m.group(1) if m else None


for _name, _p in (("event", page), ("venue", vp), ("list", lp), ("browse", bp)):
    check(f"{_name} page has og:image dimensions + alt",
          _meta_content(_p, "property", "og:image:width") == "1200"
          and _meta_content(_p, "property", "og:image:height") == "630"
          and bool(_meta_content(_p, "property", "og:image:alt")))
    check(f"{_name} page has complete twitter tags",
          all(_meta_content(_p, "name", f"twitter:{k}")
              for k in ("title", "description", "image", "image:alt")))
    check(f"{_name} page names the site", _meta_content(
        _p, "property", "og:site_name") == "Astoria Community Calendar")

check("event <title> carries the date, so a series' pages don't share one",
      "<title>Old News LIVE — Jul 24 at Grove34, Astoria</title>" in page)

check("JSON-LD carries a description", bool(ld[0].get("description")))
check("JSON-LD is an in-person event", ld[0]["eventAttendanceMode"]
      == "https://schema.org/OfflineEventAttendanceMode")
check("JSON-LD has an image", ld[0]["image"] == ["https://calendar.astoria.app/og.png"])
check("JSON-LD location has geo when geocoded",
      ld[0]["location"]["geo"]["latitude"] == 40.76107)
check("JSON-LD omits endDate when there's no end", "endDate" not in ld[0])
_ld_end = jsonld(event_page({**EV, "end": "21:30"}, SITE, [], "v"))[0]
check("JSON-LD endDate is Eastern-offset", _ld_end["endDate"] == "2026-07-24T21:30:00-04:00")
check("iso_end rolls a past-midnight end onto the next day",
      iso_end({"date": "2026-07-24", "time": "22:00", "end": "01:00"})
      == "2026-07-25T01:00:00-04:00")
_noloc = {k: v for k, v in EV.items() if k not in ("location", "lat", "lng")}
_ld_noloc = jsonld(event_page(_noloc, SITE, [], "v"))[0]
check("no scraped location -> a PostalAddress, not the venue name as an address",
      _ld_noloc["location"]["address"]["@type"] == "PostalAddress")

# withdrawn: a future event that dropped out of the artifact
with tempfile.TemporaryDirectory() as tmp:
    web, pages = setup_env(tmp)
    generate(ARTIFACT, TODAY, pages, web)
    gone = {**ARTIFACT, "events": [e for e in ARTIFACT["events"]
                                   if e.get("title") != "Cuppa Jokes"]}
    c = generate(gone, TODAY, pages, web)
    wpath = os.path.join(pages, "e", event_slug(_other), "index.html")
    w = open(wpath).read()
    check("a future event that left the calendar is stubbed", c["withdrawn"] == 1)
    check("withdrawn stub is noindex and says so",
          "noindex" in w and "no longer on the calendar" in w)
    check("withdrawn stub is not mislabelled as passed", "has passed" not in w)
    check("withdrawn stub keeps its canonical", f"/e/{event_slug(_other)}\"" in w)
    check("withdrawal is idempotent", generate(gone, TODAY, pages, web)["withdrawn"] == 0)
    generate(ARTIFACT, TODAY, pages, web)
    check("an event that comes back gets its live page back",
          "no longer on the calendar" not in open(wpath).read())

    # lastmod follows content, not the run date
    os.utime(os.path.join(pages, "browse", "index.html"), (0, 86400 * 365 * 50))
    generate(ARTIFACT, TODAY, pages, web)
    sm = open(os.path.join(pages, "sitemap.xml")).read()
    check("an unchanged page keeps its old lastmod",
          "<loc>https://calendar.astoria.app/browse</loc><lastmod>2019-" in sm)
    check("the home page's lastmod is the run date",
          "<loc>https://calendar.astoria.app/</loc><lastmod>2026-07-24<" in sm)

check("the homepage declares its canonical", '<link rel="canonical" href="https://calendar.astoria.app/"' in open(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "web", "index.html")).read())
print("all SEO audit checks passed")
