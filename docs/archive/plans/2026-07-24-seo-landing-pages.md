# SEO / Shareable Landing Pages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate static, indexable, shareable landing pages (per-event, per-venue, `/today`, `/this-weekend`, `/browse`, sitemap) from the existing refresh pipeline, without changing the calendar app's behavior.

**Architecture:** A new `src/pagegen/` package writes plain HTML into `dist/<env>/pages/` at the end of `refresh.py`, exactly as `calendar.ics` / `calendar.rss` are written today. `serve.py` gains one routing branch mapping page URLs to that directory and otherwise stays a dumb static file server. Generation is additive — the directory is never wiped, and past event pages are rewritten in place into `noindex` "this event has passed" stubs.

**Tech Stack:** Python 3 stdlib only (`html`, `json`, `re`, `os`, `datetime`, `zoneinfo`, `unicodedata`). No new dependencies. Tests are plain assert scripts in the style of `src/scripts/test_dedupe.py`.

**Spec:** `docs/superpowers/specs/2026-07-24-seo-landing-pages-design.md`

## Global Constraints

- **The in-app click path MUST NOT change.** Event rows in `src/web/app.js` continue to link directly to the authoritative external event URL. Do not route in-app clicks through these pages. The only permitted change to `src/web/index.html` is adding one footer link.
- **Python 3 stdlib only** in `src/pagegen/`. No new entries in `requirements.txt`.
- **`serve.py` must stay dependency-free** — it runs on system python3 and must not import `scrapers` or `pagegen`. It computes its own paths from `__file__`.
- **Pages live at `dist/<env>/pages/`**, a sibling of `data/`. Never under `web/` — `make build` runs `rsync -a --delete` over `web/`, which would destroy every previously-shared link.
- **Generation is additive.** Never delete or wipe the pages directory.
- **Default to not-indexable.** Missing/unparseable `site.json` → `{"base_url": "", "indexable": false}`.
- Every generated page: absolute `<link rel="canonical">`, page-specific `og:title`/`og:description`, `og:image` = `<base_url>/og.png`.
- Run tests with `.venv/bin/python src/scripts/test_pages.py` from the repo root.
- Commit style: imperative subject, `feat:` / `test:` / `docs:` prefixes, ending with `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`.

## File Structure

| File | Responsibility |
|---|---|
| `src/pagegen/__init__.py` (new) | Package marker; re-exports `generate`. |
| `src/pagegen/slugs.py` (new) | Pure slug functions. No I/O. |
| `src/pagegen/render.py` (new) | HTML templates + JSON-LD. Pure string building. |
| `src/pagegen/generate.py` (new) | Orchestration, file writing, sitemap, robots, expiry. The only module doing I/O. |
| `src/scripts/test_pages.py` (new) | Regression tests for all of the above. |
| `src/scrapers/paths.py` | Add `PAGES`, `SITE`. |
| `src/refresh.py` | Call the generator after the feed writers. |
| `src/serve.py` | Route page URLs to `pages/`. |
| `src/web/index.html` | One footer link. |
| `data/{dev,prod}/site.json` (new) | Per-env `base_url` + `indexable`. |
| `Makefile` | Copy `pagegen/` + `site.json` into the dist. |
| `CLAUDE.md` | Document the artifact, routing, and per-env indexing rule. |

---

### Task 1: Slugs

**Files:**
- Create: `src/pagegen/__init__.py`, `src/pagegen/slugs.py`
- Test: `src/scripts/test_pages.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `slugify(text, maxlen=60) -> str`, `venue_slug(community) -> str`, `event_slug(ev) -> str` where `ev` is an event dict with `date`/`community`/`title`.

- [ ] **Step 1: Write the failing test**

Create `src/scripts/test_pages.py`:

```python
"""Regression tests for the generated landing pages (src/pagegen/).
Run: .venv/bin/python src/scripts/test_pages.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pagegen.slugs import event_slug, slugify, venue_slug  # noqa: E402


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

print("\nall page tests passed")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python src/scripts/test_pages.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'pagegen'`

- [ ] **Step 3: Write the implementation**

Create `src/pagegen/__init__.py` — docstring only. The `generate` re-export is
deliberately deferred to Task 3, so every intermediate commit has a package that
imports cleanly:

```python
"""Static landing-page generation for the Astoria calendar.

Emits indexable, shareable HTML into `dist/<env>/pages/` at the end of a refresh
— the same artifact-writing pattern as calendar.ics / calendar.rss. These pages
serve INBOUND traffic (search results, pasted links); the calendar app's own
click path is untouched and still links straight to each venue's event page.
"""
```

Create `src/pagegen/slugs.py`:

```python
"""URL slugs for generated pages. Pure functions, no I/O."""
import re
import unicodedata

_NONWORD = re.compile(r"[^a-z0-9]+")


def slugify(text, maxlen=60):
    """'Old News: LIVE!' -> 'old-news-live'. Accents are folded to ASCII and
    anything else (emoji, CJK) is dropped, so a slug is always URL-safe. Long
    values truncate on a hyphen boundary to stay readable."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = _NONWORD.sub("-", s).strip("-")
    if len(s) > maxlen:
        s = s[:maxlen].rsplit("-", 1)[0].strip("-") or s[:maxlen].strip("-")
    return s


def venue_slug(community):
    """Venue path segment; falls back so an unslugifiable name still has a page."""
    return slugify(community, maxlen=48) or "venue"


def event_slug(ev):
    """'<date>-<venue>-<title>'. The leading date makes recurrences unique AND
    lets expiry decide a page is past from its path alone, with no index file."""
    date = ev.get("date") or "undated"
    return f"{date}-{venue_slug(ev.get('community'))}-{slugify(ev.get('title')) or 'event'}"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python src/scripts/test_pages.py`
Expected: PASS — every line prefixed `  ok  `, ending `all page tests passed`

- [ ] **Step 5: Commit**

```bash
git add src/pagegen/__init__.py src/pagegen/slugs.py src/scripts/test_pages.py
git commit -m "feat(pagegen): URL slugs for landing pages

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```


---

### Task 2: Page rendering

**Files:**
- Create: `src/pagegen/render.py`
- Modify: `src/scripts/test_pages.py`

**Interfaces:**
- Consumes: `slugs.event_slug`, `slugs.venue_slug`.
- Produces:
  - `iso_start(ev) -> str | None`
  - `event_page(ev, site, venue_events, asset_v) -> str`
  - `venue_page(name, community, events, rules, site, asset_v) -> str`
  - `list_page(slug, heading, intro, events, site, asset_v) -> str`
  - `browse_page(venues, site, asset_v) -> str` where `venues` is a list of `(display_name, slug, count)`
  - `passed_stub(meta, site, asset_v) -> str` where `meta` is `{"date","community","title"}`
  - `read_meta(html) -> dict` and constants `META_PREFIX`, `PASSED_MARKER`
  - `site` throughout is a dict `{"base_url": str, "indexable": bool}`

- [ ] **Step 1: Write the failing test**

Append to `src/scripts/test_pages.py`, immediately before the final `print`:

```python
# --- rendering -------------------------------------------------------------
import json as _json  # noqa: E402
import re as _re  # noqa: E402

from pagegen.render import (PASSED_MARKER, browse_page, event_page,  # noqa: E402
                            iso_start, list_page, passed_stub, read_meta,
                            venue_page)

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
check("event page og:title is page-specific", 'property="og:title"' in page
      and "Old News LIVE" in page)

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python src/scripts/test_pages.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'pagegen.render'`

- [ ] **Step 3: Write the implementation**

Create `src/pagegen/render.py`:

```python
"""HTML templates for the generated landing pages. Pure string building — the
caller does all I/O.

Every page is plain semantic HTML reusing the app's stylesheet. Deliberately no
app.js and no Leaflet: these are text-and-links pages for people arriving from a
search result or a pasted link, and loading a map library for decoration would
be the wrong trade. Location renders as an address plus an external maps link.
"""
import html
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .slugs import event_slug, venue_slug

EASTERN = ZoneInfo("America/New_York")

# A machine-readable breadcrumb in each event page so expiry can rewrite the page
# later using only the file itself — no side index to keep in sync.
META_PREFIX = "<!--astoria-meta "
PASSED_MARKER = "<!--astoria-passed-->"
_META_RE = re.compile(re.escape(META_PREFIX) + r"(\{.*?\})-->", re.S)

WD_LONG = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
           "Saturday", "Sunday"]
_BYDAY = {"Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday",
          "Thu": "Thursday", "Fri": "Friday", "Sat": "Saturday",
          "Sun": "Sunday"}


def esc(s):
    return html.escape(str(s or ""), quote=True)


def iso_start(ev):
    """schema.org startDate: '2026-07-24T19:30:00-04:00', or a bare date when the
    event has no clock time (schema.org permits date-only). Uses America/New_York
    so DST is handled — a July event is -04:00, a January one -05:00."""
    d = ev.get("date")
    if not d:
        return None
    t = ev.get("time")
    if not t:
        return d
    try:
        return datetime.strptime(f"{d} {t}", "%Y-%m-%d %H:%M").replace(
            tzinfo=EASTERN).isoformat()
    except ValueError:
        return d


def fmt_date(d):
    try:
        dt = datetime.strptime(d, "%Y-%m-%d")
    except (ValueError, TypeError):
        return d or ""
    return f"{WD_LONG[dt.weekday()]}, {dt.strftime('%B')} {dt.day}, {dt.year}"


def fmt_time(t):
    try:
        h, m = (int(x) for x in t.split(":"))
    except (ValueError, AttributeError):
        return ""
    ap = "PM" if h >= 12 else "AM"
    h12 = ((h + 11) % 12) + 1
    return f"{h12}:{m:02d} {ap}"


def describe_rule(ev):
    """'Trivia Night — every Tuesday, 8:00 PM' from a recurring rule. Rules are
    described, never expanded: app.js owns expansion and duplicating it here
    would be a second implementation free to drift."""
    r = ev.get("recurring") or {}
    day = _BYDAY.get(r.get("byday"), "")
    freq = "every" if r.get("freq") == "weekly" else "monthly on the"
    when = f"{freq} {day}".strip() if day else "regularly"
    t = fmt_time(ev.get("time"))
    return f"{when}, {t}" if t else when


def maps_link(ev):
    if isinstance(ev.get("lat"), (int, float)) and isinstance(ev.get("lng"), (int, float)):
        return f"https://www.openstreetmap.org/?mlat={ev['lat']}&mlon={ev['lng']}#map=18/{ev['lat']}/{ev['lng']}"
    loc = ev.get("location")
    return f"https://www.openstreetmap.org/search?query={esc(loc)}" if loc else ""


def read_meta(page_html):
    """Parse the astoria-meta breadcrumb back out of a rendered page."""
    m = _META_RE.search(page_html or "")
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except ValueError:
        return {}


def _shell(*, title, description, path, body, site, asset_v, jsonld=None,
           noindex=False, meta=None):
    base = (site.get("base_url") or "").rstrip("/")
    canonical = f"{base}{path}"
    robots = ('\n  <meta name="robots" content="noindex">'
              if noindex or not site.get("indexable") else "")
    ld = (f'\n  <script type="application/ld+json">{json.dumps(jsonld)}</script>'
          if jsonld else "")
    crumb = (f"{META_PREFIX}{json.dumps(meta)}-->" if meta else "")
    v = f"?v={esc(asset_v)}" if asset_v else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <link rel="canonical" href="{esc(canonical)}">{robots}
  <meta property="og:type" content="website">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <meta property="og:url" content="{esc(canonical)}">
  <meta property="og:image" content="{esc(base)}/og.png">
  <meta name="twitter:card" content="summary_large_image">
  <link rel="stylesheet" href="/style.css{v}">{ld}
</head>
<body class="page">{crumb}
  <header class="page-head">
    <p class="page-home"><a href="/">astoria community calendar</a></p>
  </header>
  <main class="wrap page-main">
{body}
  </main>
  <footer class="footer">
    <div class="wrap">
      <p><a href="/">See everything on in Astoria →</a></p>
    </div>
  </footer>
</body>
</html>
"""


def _event_li(ev):
    when = fmt_date(ev.get("date"))
    t = fmt_time(ev.get("time"))
    href = ev.get("url") or ev.get("source_url") or "#"
    return (f'      <li><a href="{esc(href)}">{esc(ev.get("title"))}</a>'
            f' <span class="when">{esc(when)}{(" · " + t) if t else ""}</span>'
            f' <span class="where">{esc(ev.get("community"))}</span></li>')


def event_page(ev, site, venue_events, asset_v):
    title = ev.get("title") or "Event"
    venue = ev.get("community") or ""
    when = fmt_date(ev.get("date"))
    t = fmt_time(ev.get("time"))
    desc = f"{title} — {when}{(' at ' + t) if t else ''} at {venue} in Astoria, Queens."
    href = ev.get("url") or ev.get("source_url") or ""
    vslug = venue_slug(venue)
    ml = maps_link(ev)
    others = [e for e in (venue_events or [])
              if e.get("date") and event_slug(e) != event_slug(ev)][:8]
    body = f"""    <article class="page-event">
      <h1>{esc(title)}</h1>
      <p class="page-when">{esc(when)}{(" · " + t) if t else ""}</p>
      <p class="page-where">{esc(venue)}{(" · " + esc(ev.get("location"))) if ev.get("location") else ""}</p>
      {f'<p><a class="cta-btn" href="{esc(href)}">Details &amp; tickets →</a></p>' if href else ""}
      {f'<p><a href="{esc(ml)}">Open in maps</a></p>' if ml else ""}
      <p><a href="/venue/{esc(vslug)}">More at {esc(venue)} →</a></p>
    </article>"""
    if others:
        body += ('\n    <section class="page-more">\n      <h2>Also at '
                 + esc(venue) + "</h2>\n      <ul>\n"
                 + "\n".join(_event_li(e) for e in others) + "\n      </ul>\n    </section>")
    ld = {
        "@context": "https://schema.org", "@type": "Event", "name": title,
        "startDate": iso_start(ev),
        "eventStatus": "https://schema.org/EventScheduled",
        "url": f"{(site.get('base_url') or '').rstrip('/')}/e/{event_slug(ev)}",
        "location": {"@type": "Place", "name": venue,
                     "address": ev.get("location") or venue},
    }
    if href:
        ld["offers"] = {"@type": "Offer", "url": href}
    return _shell(title=f"{title} — {venue}, Astoria", description=desc,
                  path=f"/e/{event_slug(ev)}", body=body, site=site,
                  asset_v=asset_v, jsonld=ld,
                  meta={"date": ev.get("date"), "community": venue, "title": title})


def venue_page(name, community, events, rules, site, asset_v):
    community = community or {}
    slug = venue_slug(name)
    blurb = community.get("description") or f"Upcoming events at {name} in Astoria, Queens."
    body = [f'    <article class="page-venue">\n      <h1>{esc(name)}</h1>',
            f'      <p>{esc(blurb)}</p>']
    if community.get("url"):
        body.append(f'      <p><a href="{esc(community["url"])}">{esc(name)}\'s own site →</a></p>')
    if events:
        body.append('    </article>\n    <section class="page-more">\n      <h2>Upcoming</h2>\n      <ul>')
        body.extend(_event_li(e) for e in events)
        body.append("      </ul>\n    </section>")
    else:
        body.append("    </article>")
    if rules:
        body.append('    <section class="page-more">\n      <h2>Regular events</h2>\n      <ul>')
        body.extend(f'      <li>{esc(r.get("title"))} — {esc(describe_rule(r))}</li>'
                    for r in rules)
        body.append("      </ul>\n    </section>")
    base = (site.get("base_url") or "").rstrip("/")
    ld = {
        "@context": "https://schema.org", "@type": "Place", "name": name,
        "url": f"{base}/venue/{slug}",
        "address": {"@type": "PostalAddress", "addressLocality": "Astoria",
                    "addressRegion": "NY"},
    }
    return _shell(title=f"{name} — upcoming events in Astoria",
                  description=blurb, path=f"/venue/{slug}",
                  body="\n".join(body), site=site, asset_v=asset_v, jsonld=ld)


def list_page(slug, heading, intro, events, site, asset_v):
    body = [f'    <article class="page-list">\n      <h1>{esc(heading)}</h1>',
            f'      <p>{esc(intro)}</p>\n    </article>']
    if events:
        body.append('    <section class="page-more">\n      <ul>')
        body.extend(_event_li(e) for e in events)
        body.append("      </ul>\n    </section>")
    else:
        body.append('    <p class="empty">Nothing listed right now — '
                    '<a href="/">see the full calendar</a>.</p>')
    return _shell(title=f"{heading} — Astoria community calendar",
                  description=intro, path=f"/{slug}", body="\n".join(body),
                  site=site, asset_v=asset_v)


def browse_page(venues, site, asset_v):
    rows = "\n".join(
        f'      <li><a href="/venue/{esc(s)}">{esc(n)}</a> '
        f'<span class="when">{c} upcoming</span></li>'
        for n, s, c in venues)
    body = (f'    <article class="page-list">\n      <h1>Venues in Astoria</h1>\n'
            f'      <p>Every place with something coming up.</p>\n    </article>\n'
            f'    <section class="page-more">\n      <ul>\n{rows}\n      </ul>\n'
            f'    </section>')
    return _shell(title="Astoria venues — community calendar",
                  description="Browse Astoria venues and their upcoming events.",
                  path="/browse", body=body, site=site, asset_v=asset_v)


def passed_stub(meta, site, asset_v):
    """Replaces an event page once its date is behind us: the shared link keeps
    working, but the page is noindex and points at what's next instead."""
    title = meta.get("title") or "This event"
    venue = meta.get("community") or ""
    vslug = venue_slug(venue)
    body = (f'    {PASSED_MARKER}\n    <article class="page-event">\n'
            f'      <h1>{esc(title)}</h1>\n'
            f'      <p>This event has passed.</p>\n'
            f'      <p><a href="/venue/{esc(vslug)}">See what\'s coming up at '
            f'{esc(venue)} →</a></p>\n    </article>')
    return _shell(title=f"{title} — past event", description="This event has passed.",
                  path=f"/e/{event_slug(meta)}", body=body, site=site,
                  asset_v=asset_v, noindex=True)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python src/scripts/test_pages.py`
Expected: PASS, ending `all page tests passed`

- [ ] **Step 5: Commit**

```bash
git add src/pagegen/render.py src/scripts/test_pages.py
git commit -m "feat(pagegen): HTML + JSON-LD templates for landing pages

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 3: Generation, sitemap, robots, expiry

**Files:**
- Create: `src/pagegen/generate.py`
- Modify: `src/scrapers/paths.py`, `src/scripts/test_pages.py`

**Interfaces:**
- Consumes: everything from `render.py` and `slugs.py`.
- Produces: `generate(artifact, today, pages_dir, web_dir) -> dict` returning counts `{"events": int, "venues": int, "expired": int}`; `load_site(base_dir) -> dict`; `asset_version(web_dir) -> str`; `weekend_range(today) -> (date, date)`; `expire_past(pages_dir, today, site, asset_v) -> int`.

- [ ] **Step 1: Write the failing test**

Append to `src/scripts/test_pages.py`, before the final `print`:

```python
# --- generation ------------------------------------------------------------
import datetime as _dt  # noqa: E402
import tempfile  # noqa: E402

from pagegen.generate import (asset_version, generate, load_site,  # noqa: E402
                              weekend_range)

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
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web")) != "")
```

Then, in the `generate(...)` calls above, the `site` comes from `pages_dir`'s parent — so also update the two `gen`/`generate` call sites to write a `site.json` next to `pages`. Replace the `with tempfile.TemporaryDirectory() as tmp:` block's first two lines with:

```python
with tempfile.TemporaryDirectory() as tmp:
    with open(os.path.join(tmp, "site.json"), "w") as fh:
        fh.write('{"base_url": "https://calendar.astoria.app", "indexable": true}')
    counts, pages = gen(tmp, None)
```

and add to the robots checks:

```python
    check("indexable robots allows and points at the sitemap",
          "Sitemap:" in open(os.path.join(pages, "robots.txt")).read())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python src/scripts/test_pages.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'pagegen.generate'`

- [ ] **Step 3: Write the implementation**

First add to `src/scrapers/paths.py`, immediately after the `LOG = ...` line:

```python
# generated landing pages (dist/<env>/pages) — a SIBLING of data/, never under
# web/: `make build` runs `rsync --delete` over web/, which would destroy every
# previously-shared page URL on each deploy.
PAGES = os.path.join(os.path.dirname(DATA), "pages")
SITE = os.path.join(BASE, "site.json")
```

Then add the re-export to `src/pagegen/__init__.py`, after its docstring:

```python
from .generate import generate  # noqa: F401
```

Create `src/pagegen/generate.py`:

```python
"""Write the landing pages into dist/<env>/pages/.

Additive by design: the directory is NEVER wiped, so a link someone pasted last
week keeps working. Each run (re)writes pages for current events, then rewrites
any page whose date has passed into a noindex 'this event has passed' stub.
"""
import datetime
import json
import os
import re

from .render import (PASSED_MARKER, browse_page, event_page, list_page,
                     passed_stub, read_meta, venue_page)
from .slugs import event_slug, venue_slug

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_V_RE = re.compile(r"(?:style\.css|app\.js)\?v=([A-Za-z0-9._-]+)")


def load_site(base_dir):
    """Per-env {base_url, indexable}. Deliberately NOT in sources.json, which
    `make promote-sources` copies dev->prod wholesale. Any problem reading it
    defaults to not-indexable: the safe direction is not publishing."""
    try:
        with open(os.path.join(base_dir, "site.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        return {"base_url": str(cfg.get("base_url") or ""),
                "indexable": bool(cfg.get("indexable"))}
    except (OSError, ValueError):
        return {"base_url": "", "indexable": False}


def asset_version(web_dir):
    """The ?v= cache-buster from index.html, so pages reference the same
    immutable stylesheet URL as the app and there's one place to bump."""
    try:
        with open(os.path.join(web_dir, "index.html"), encoding="utf-8") as fh:
            m = _V_RE.search(fh.read())
        return m.group(1) if m else ""
    except OSError:
        return ""


def weekend_range(today):
    """Fri-Sun. Mon-Thu look ahead to the coming weekend; Fri/Sat/Sun start today
    so the page never advertises days already gone."""
    wd = today.weekday()
    start = today + datetime.timedelta(days=4 - wd) if wd <= 3 else today
    return start, start + datetime.timedelta(days=6 - start.weekday())


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _write_page(pages_dir, rel, text):
    _write(os.path.join(pages_dir, rel, "index.html"), text)


def expire_past(pages_dir, today, site, asset_v):
    """Rewrite event pages whose date has passed into noindex stubs. The date is
    the leading part of the slug, so deciding needs no index file; the page's own
    astoria-meta breadcrumb supplies the title/venue for the stub."""
    edir = os.path.join(pages_dir, "e")
    if not os.path.isdir(edir):
        return 0
    stamp, n = today.isoformat(), 0
    for slug in os.listdir(edir):
        d = slug[:10]
        if not _DATE_RE.match(d) or d >= stamp:
            continue
        path = os.path.join(edir, slug, "index.html")
        try:
            with open(path, encoding="utf-8") as fh:
                existing = fh.read()
        except OSError:
            continue
        if PASSED_MARKER in existing:      # already a stub — idempotent
            continue
        meta = read_meta(existing) or {"date": d, "community": "", "title": slug}
        _write(path, passed_stub(meta, site, asset_v))
        n += 1
    return n


def generate(artifact, today, pages_dir, web_dir):
    """Write every page for `today`, then expire anything now in the past.
    Communities come from the artifact itself, so no registry argument is needed."""
    site = load_site(os.path.dirname(pages_dir))
    asset_v = asset_version(web_dir)
    stamp = today.isoformat()
    events = artifact.get("events") or []
    dated = sorted((e for e in events if e.get("date") and e["date"] >= stamp),
                   key=lambda e: (e["date"], e.get("time") or "99:99"))
    rules = [e for e in events if not e.get("date") and e.get("recurring")]

    by_venue, rules_by_venue = {}, {}
    for e in dated:
        by_venue.setdefault(e.get("community") or "", []).append(e)
    for r in rules:
        rules_by_venue.setdefault(r.get("community") or "", []).append(r)

    for e in dated:
        _write_page(pages_dir, os.path.join("e", event_slug(e)),
                    event_page(e, site, by_venue.get(e.get("community") or "", []),
                               asset_v))

    communities = {c.get("name"): c for cat in (artifact.get("categories") or [])
                   for c in (cat.get("communities") or [])}
    venue_rows = []
    for name in sorted(set(by_venue) | set(rules_by_venue)):
        if not name:
            continue
        evs, rls = by_venue.get(name, []), rules_by_venue.get(name, [])
        _write_page(pages_dir, os.path.join("venue", venue_slug(name)),
                    venue_page(name, communities.get(name), evs, rls, site, asset_v))
        venue_rows.append((name, venue_slug(name), len(evs)))

    ws, we = weekend_range(today)
    _write_page(pages_dir, "today", list_page(
        "today", "Astoria today", "Everything happening in Astoria today.",
        [e for e in dated if e["date"] == stamp], site, asset_v))
    _write_page(pages_dir, "this-weekend", list_page(
        "this-weekend", "This weekend in Astoria",
        "Friday through Sunday around the neighborhood.",
        [e for e in dated if ws.isoformat() <= e["date"] <= we.isoformat()],
        site, asset_v))
    _write_page(pages_dir, "browse", browse_page(venue_rows, site, asset_v))

    base = (site.get("base_url") or "").rstrip("/")
    urls = ([f"{base}/", f"{base}/today", f"{base}/this-weekend", f"{base}/browse"]
            + [f"{base}/venue/{s}" for _, s, _ in venue_rows]
            + [f"{base}/e/{event_slug(e)}" for e in dated])
    _write(os.path.join(pages_dir, "sitemap.xml"),
           '<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "".join(f"  <url><loc>{u}</loc><lastmod>{stamp}</lastmod></url>\n"
                     for u in urls)
           + "</urlset>\n")

    _write(os.path.join(pages_dir, "robots.txt"),
           f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n"
           if site.get("indexable") else "User-agent: *\nDisallow: /\n")

    return {"events": len(dated), "venues": len(venue_rows),
            "expired": expire_past(pages_dir, today, site, asset_v)}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python src/scripts/test_pages.py`
Expected: PASS, ending `all page tests passed`

- [ ] **Step 5: Commit**

```bash
git add src/pagegen/generate.py src/pagegen/__init__.py src/scrapers/paths.py src/scripts/test_pages.py
git commit -m "feat(pagegen): generation, sitemap, robots, past-page expiry

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 4: Wire into refresh + build + per-env config

**Files:**
- Modify: `src/refresh.py`, `Makefile`
- Create: `data/dev/site.json`, `data/prod/site.json`

**Interfaces:**
- Consumes: `pagegen.generate`, `paths.PAGES`, `paths.WEB`.
- Produces: pages on disk after every refresh.

- [ ] **Step 1: Create the per-env site config**

`data/dev/site.json` — dev is publicly reachable, so it must never be indexed:

```json
{
  "base_url": "https://calendar.ubbe.nyc",
  "indexable": false
}
```

`data/prod/site.json`:

```json
{
  "base_url": "https://calendar.astoria.app",
  "indexable": true
}
```

- [ ] **Step 2: Teach the build to copy pagegen + site.json**

In `Makefile`, in the `build:` target, after the `rsync -a --delete src/scrapers/ $(DIST)/scrapers/` line add:

```make
	rsync -a --delete src/pagegen/ $(DIST)/pagegen/
```

and after the `cp data/$(ENV)/venues.json ...` line add:

```make
	cp data/$(ENV)/site.json $(DIST)/site.json 2>/dev/null || echo '{"base_url":"","indexable":false}' > $(DIST)/site.json
```

- [ ] **Step 3: Call the generator from refresh.py**

In `src/refresh.py`, change the paths import (around line 35) to add `PAGES` and `WEB`:

```python
from scrapers.paths import (CALENDAR_ICS, CALENDAR_RSS, COMMUNITIES as OUT,
                            PAGES, WEB,
                            REPORT, ROTATION, SOURCES, VENUES, ensure_data_dir)
```

Add this function next to `write_rss_feed`:

```python
def write_landing_pages(artifact, today):
    """Static per-event/venue landing pages for search + sharing. Failure here
    must never sink a refresh — the calendar itself does not depend on them."""
    try:
        from pagegen import generate
        counts = generate(artifact, today, PAGES, WEB)
        log(f"  pages: {counts['events']} events, {counts['venues']} venues"
            f", {counts['expired']} expired")
    except Exception as exc:  # noqa: BLE001 — isolation, same as the feed writers
        log(f"  pages: FAILED ({type(exc).__name__}: {exc})")
```

Then after the existing `write_rss_feed(artifact["events"], today)` line (~line 407) add:

```python
    write_landing_pages(artifact, today)
```

- [ ] **Step 4: Deploy dev and verify pages appear**

Run:
```bash
make deploy ENV=dev 2>&1 | grep -E "pages:|deployed"
ls dist/dev/pages/ && ls dist/dev/pages/e | head -3
cat dist/dev/pages/robots.txt
```
Expected: a `pages:` line with non-zero events/venues; `pages/` contains `e/`, `venue/`, `today/`, `this-weekend/`, `browse/`, `sitemap.xml`, `robots.txt`; **`robots.txt` reads `User-agent: *` / `Disallow: /`** (dev must not be indexable).

- [ ] **Step 5: Verify a rebuild does not destroy pages**

Run:
```bash
ls dist/dev/pages/e | wc -l && make build ENV=dev >/dev/null && ls dist/dev/pages/e | wc -l
```
Expected: the two counts are identical (this guards the sibling-directory decision).

- [ ] **Step 6: Commit**

```bash
git add src/refresh.py Makefile data/dev/site.json data/prod/site.json
git commit -m "feat: generate landing pages during refresh

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 5: Serve the pages + footer link

**Files:**
- Modify: `src/serve.py`, `src/web/index.html`

**Interfaces:**
- Consumes: the `dist/<env>/pages/` tree from Task 4.
- Produces: HTTP routes for `/e/`, `/venue/`, `/browse`, `/this-weekend`, `/today`, `/sitemap.xml`, `/robots.txt`.

- [ ] **Step 1: Add the pages route to serve.py**

In `src/serve.py`, after the `DATA = os.path.join(ROOT, "data")` line add:

```python
PAGES = os.path.join(ROOT, "pages")

# Generated landing pages (see pagegen/). Prefixes match a whole path segment;
# the exact set avoids "/browse" also catching something like "/browsers".
_PAGE_PREFIXES = ("/e/", "/venue/")
_PAGE_EXACT = ("/browse", "/browse/", "/this-weekend", "/this-weekend/",
               "/today", "/today/", "/sitemap.xml", "/robots.txt")
```

Then in `translate_path`, replace:

```python
        if clean.startswith("/data/"):
            base, rel = DATA, clean[len("/data/"):]
        else:
            base, rel = WEB, clean.lstrip("/")
```

with:

```python
        if clean.startswith("/data/"):
            base, rel = DATA, clean[len("/data/"):]
        elif clean.startswith(_PAGE_PREFIXES) or clean in _PAGE_EXACT:
            base, rel = PAGES, clean.lstrip("/")
        else:
            base, rel = WEB, clean.lstrip("/")
```

- [ ] **Step 2: Add the one footer link**

In `src/web/index.html`, in the `<p class="footer-links">` block, after the "Suggest a source" button and its separator, add:

```html
        <button type="button" class="linklike" id="about-open">About</button>
        <span aria-hidden="true">·</span>
        <button type="button" class="linklike" id="suggest-link">Suggest a source</button>
        <span aria-hidden="true">·</span>
        <a class="linklike" href="/browse">Browse venues</a>
        <span aria-hidden="true">·</span>
        <a class="linklike" href="/data/calendar.rss">RSS</a>
```

(No `?v=` bump needed — `index.html` is served `no-cache`.)

- [ ] **Step 3: Deploy and restart, then verify routing**

`serve.py` changed, so the service must restart:

```bash
make deploy ENV=dev && make svc-restart ENV=dev
curl -s -o /dev/null -w "%{http_code} " http://127.0.0.1:8780/browse
curl -s -o /dev/null -w "%{http_code} " http://127.0.0.1:8780/this-weekend
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8780/robots.txt
curl -s http://127.0.0.1:8780/robots.txt
curl -s -o /dev/null -w "app still 200: %{http_code}\n" http://127.0.0.1:8780/
```
Expected: `200 200 200`, robots showing `Disallow: /`, and the app itself still `200`.

- [ ] **Step 4: Verify an event page end to end**

```bash
SLUG=$(ls dist/dev/pages/e | head -1)
curl -s "http://127.0.0.1:8780/e/$SLUG" | grep -c "application/ld+json"
curl -s "http://127.0.0.1:8780/e/$SLUG" | grep -o 'rel="canonical" href="[^"]*"'
```
Expected: `1`, and a canonical on `https://calendar.ubbe.nyc/e/<slug>`.

- [ ] **Step 5: Commit**

```bash
git add src/serve.py src/web/index.html
git commit -m "feat: serve landing pages + footer browse link

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 6: Verify against real data, then document

**Files:**
- Modify: `CLAUDE.md`

**Interfaces:**
- Consumes: the deployed dev environment.
- Produces: verified behavior + documentation. No prod deploy (that is the user's call).

- [ ] **Step 1: Validate the JSON-LD actually parses on real pages**

```bash
.venv/bin/python - <<'PY'
import glob, json, re, sys
bad = 0
for p in glob.glob("dist/dev/pages/e/*/index.html")[:40]:
    html = open(p, encoding="utf-8").read()
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            d = json.loads(block)
            assert d["@type"] == "Event" and d["name"] and d["startDate"]
        except Exception as e:
            bad += 1; print("BAD", p, e)
print("checked 40 event pages, bad:", bad)
PY
```
Expected: `bad: 0`.

- [ ] **Step 2: Confirm the app's behavior is untouched**

```bash
git diff $(git log --format=%H -1 --before="@{1 hour ago}" 2>/dev/null || echo HEAD~6) -- src/web/app.js | head -20
```
Expected: **no changes to `src/web/app.js`** — that file owns the click path, which the global constraint forbids changing. `src/web/index.html` gaining one footer link is expected, and `src/web/style.css` may gain new `.page-*` rules in Step 3 (additive selectors only, used solely by the generated pages — they must not modify any existing rule).

- [ ] **Step 3: Screenshot a landing page**

```bash
rm -rf /tmp/chromeprofile
SLUG=$(ls dist/dev/pages/e | head -1)
chromium --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
  --user-data-dir=/tmp/chromeprofile --window-size=1000,900 \
  --virtual-time-budget=6000 --screenshot=/tmp/landing.png \
  "http://127.0.0.1:8780/e/$SLUG"
```
Then `Read` `/tmp/landing.png` and confirm it is legible and styled — the pages reuse `style.css`, which has no rules for the `page-*` classes, so if it looks unstyled/cramped, add a small `.page-*` block to `src/web/style.css` and bump the `?v=` token in `index.html` (both files, same token).

- [ ] **Step 4: Document in CLAUDE.md**

In the "Layout" section's `src/` list, after the `scrapers/` entry, add:

```markdown
- `pagegen/` — static landing pages written into `dist/<env>/pages/` at the end of
  every refresh (`slugs.py` URL slugs, `render.py` HTML+JSON-LD, `generate.py` I/O
  + sitemap + robots + expiry). Serves INBOUND traffic only — search results and
  pasted links. **The app's own click path is unchanged**: event rows still link
  straight to the venue's authoritative event page.
  - Pages live at `dist/<env>/pages/` — a SIBLING of `data/`, never under `web/`
    (`make build` runs `rsync --delete` over `web/` and would destroy every
    previously-shared URL).
  - Generation is **additive**; the dir is never wiped. Each run rewrites pages
    whose date has passed into `noindex` "this event has passed" stubs, so old
    shared links keep working without accumulating thin content.
  - Recurring rules are **described** on venue pages ("every Tuesday, 8:00 PM"),
    never expanded — `app.js` owns expansion and a second implementation would drift.
  - **Indexing is per-env** via `data/<env>/site.json` (`base_url`, `indexable`).
    Dev is publicly reachable, so it emits `robots.txt: Disallow: /`; only prod is
    indexable. Deliberately NOT in `sources.json`, which `promote-sources` copies
    dev→prod wholesale — that would silently de-index prod. Missing config
    defaults to not-indexable.
  - `src/scripts/test_pages.py` is the regression check.
  - **`serve.py` routes `/e/ /venue/ /browse /this-weekend /today /sitemap.xml
    /robots.txt` → `pages/`; changing it needs `make svc-restart ENV=<env>`.**
```

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: document the pagegen landing-page artifact

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

- [ ] **Step 6: Report to the user (do NOT deploy prod)**

Summarize: page counts by type, that dev is `Disallow: /`, and that prod promotion + Google Search Console verification are the remaining steps and are the user's call.

---

## Deferred (explicitly not in this plan)

Per the spec's non-goals: no generated per-event preview images, no topic pages (`/open-mics`), no `/go/<slug>` outbound-click counting, no RSVP/comments, and no change to the in-app click path.
