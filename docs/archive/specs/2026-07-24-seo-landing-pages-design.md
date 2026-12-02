# Shareable + indexable landing pages

**Date:** 2026-07-24
**Status:** designed, not implemented
**Goal:** more Astoria neighbors find the calendar, via Google search and via links
pasted into group chats / r/astoria / Instagram.

## Problem

The calendar is a single-page app with exactly one URL. Three consequences:

1. **Nothing to index.** Google sees one page whose content is injected by JS.
   Long-tail queries the calendar could plausibly own — "astoria open mic
   thursday", "trivia night astoria", "grove 34 schedule" — return nothing of ours.
2. **Nothing to share.** You cannot link a neighbor to one event. A pasted link
   lands everyone on the generic month grid.
3. **No preview.** Every paste unfurls the same site-wide card, so a shared link
   carries none of the event's information.

## Constraint that shapes everything

**The in-app click path does not change.** Clicking an event row in the calendar
continues to go straight to the authoritative event page on the venue's own site
(the behavior established 2026-07-23/24: official source beats aggregator, event
page beats home page). The new pages are a **parallel surface for inbound
traffic** — people arriving from a search result or a pasted link — never an
interstitial in the internal click path.

This rules out the common pattern of routing every in-app click through a local
detail page. Accepted cost: the new pages are weakly linked from the app (one
footer entry), so search engines discover them mainly through the sitemap and
through the pages' links to each other.

## Approach

**Generate static HTML during refresh.** A new `src/pages.py` runs at the end of
`refresh.py` and writes files into `dist/<env>/pages/`. `serve.py` gains one
route prefix and otherwise stays a dumb static file server.

This is the same shape as the existing `calendar.ics` / `calendar.rss` writers —
the refresh emits artifacts, the server hands out files. It costs nothing at
request time (important on a Pi), edge-caches cleanly through Cloudflare, and
adds no dependencies.

Rejected alternatives:

- **Render on demand in `serve.py`.** Always current, but turns a deliberately
  dependency-free static server into a templating app, parses `communities.json`
  on every crawler hit, and complicates edge caching.
- **Client-side routing + prerender step.** Build complexity plus a JS dependency
  for content that is fundamentally static text.

## Page types

| URL | Purpose | Lifetime |
|---|---|---|
| `/e/<YYYY-MM-DD>-<venue>-<title>` | one event; the paste target | permanent (expires in place) |
| `/venue/<slug>` | a venue's upcoming events; the durable SEO asset | permanent, content refreshes |
| `/this-weekend` | Fri–Sun, always current | permanent, content refreshes |
| `/today` | today's events | permanent, content refreshes |
| `/browse` | index of all venue pages; crawler entry point | permanent |
| `/sitemap.xml`, `/robots.txt` | discovery | permanent |

**Venue pages are generated only for communities with ≥1 dated upcoming event or
≥1 recurring rule.** A page listing nothing is exactly the thin content that
hurts a domain. Communities without either remain visible in the app's Groups
view as before.

**Recurring rules are described, not expanded.** The artifact stores weekly
fixtures (bar trivia, jazz nights) as rules that `app.js` expands client-side.
Re-implementing that expansion in Python would duplicate logic that could drift.
Instead, venue pages render a "Regular events" section straight from the rule
("Trivia Night — every Tuesday, 8:00 PM"). This still puts the phrase on an
indexable page — which is the SEO goal — without per-occurrence event pages,
which are the less shareable kind anyway.

Every page is written as `<slug>/index.html` so URLs stay extensionless; the
directory-index handling already in `serve.py` resolves them with no extra logic.

Topic pages (`/open-mics`, `/trivia-nights`) are deliberately **not** in scope
until venue pages demonstrate they can rank.

### Slugs

`slugify(text)` = lowercase, non-alphanumerics → `-`, collapse repeats, trim,
cap length. Event slug is `<date>-<venue-slug>-<title-slug>`; the leading date
guarantees uniqueness across recurrences and lets expiry work off the filename
alone.

Slugs derive from scraped titles, so a source that rewords a title produces a new
URL and leaves the old page behind. That is acceptable — the old page persists
and expires normally. Venue renames (e.g. "The Quays Pub") likewise orphan the
old venue URL; if this becomes common, add an alias map later.

## Page anatomy

Each page is plain semantic HTML styled with the existing `style.css` (referenced
absolutely, with the current `?v=` token — `pages.py` reads that token out of
`web/index.html` so there is one source of truth for cache-busting). No Leaflet,
no `app.js`: landing pages are text and links. Location renders as an address
plus an "open in maps" link rather than an embedded map.

Every page carries:

- `<title>` and `<meta name="description">` written from the event/venue
- `<link rel="canonical">` to its own absolute URL on the env's `base_url`
- `og:title` / `og:description` / `og:url` specific to the page, and `og:image`
  pointing at the existing site-wide `og.png`
- **JSON-LD structured data** — `Event` on event pages (name, `startDate` with
  Eastern offset, `location` as a `Place` with `PostalAddress`, `url`), and
  `Place` + `ItemList` of events on venue pages. This is the highest-leverage
  element for search: it is what enables Google's event rich results.
- a prominent link to the authoritative source URL — the page's primary action
- cross-links: event → its venue page; venue → its events; both → the calendar app

Cache headers need no change: these paths do not start with `/data/` and carry no
`?v=`, so `serve.py`'s existing rule serves them `no-cache`, which is correct for
content that refreshes every 3h.

## Freshness and expiry

Generation is **additive — the directory is never wiped**, so a link pasted last
week never 404s.

Each refresh writes pages for all current events, then scans `pages/e/` for
filenames whose date is in the past and rewrites those into a short stub:

- a plain "this event has passed" statement
- `<meta name="robots" content="noindex">`
- a link to the venue's page and its upcoming events

Shared links stay alive and useful; Google is not accumulating thin dead pages.
Rewriting is idempotent — an already-stubbed page is detected and skipped.

## Per-environment indexing

Dev (`calendar.ubbe.nyc`) and prod (`calendar.astoria.app`) are both publicly
reachable through the cloudflared tunnel. Publishing both would split search
authority across duplicate content.

Each env gets its own **`data/<env>/site.json`**:

```json
{ "base_url": "https://calendar.astoria.app", "indexable": true }
```

**Deliberately NOT inside `sources.json`.** `make promote-sources` copies
`data/dev/sources.json` over prod wholesale, so a `site` block living there would
overwrite prod's config with dev's `indexable: false` on the next content
promotion — silently de-indexing the live site. A separate per-env file that
promotion never touches removes the foot-gun entirely. Missing or unparseable
`site.json` defaults to `{"base_url": "", "indexable": false}` — the safe
direction is *not* publishing.

- **prod:** `indexable: true` → normal `robots.txt`, sitemap referenced
- **dev:** `indexable: false` → `robots.txt` with `Disallow: /`, and every page
  gets `<meta name="robots" content="noindex">`

Canonical URLs always use the generating env's own `base_url`.

## Changes by file

- **`src/pages.py`** (new) — slugify, the page templates, sitemap/robots writers,
  expiry scan. Self-contained; takes the refresh's in-memory data.
- **`src/refresh.py`** — call `pages.generate(...)` after the feed writers.
- **`src/scrapers/paths.py`** — add `PAGES = os.path.join(os.path.dirname(DATA), "pages")`,
  i.e. `dist/<env>/pages/`, a **sibling of `data/`**.
  This location is load-bearing: `make build` runs `rsync -a --delete` over
  `dist/<env>/web/` and `dist/<env>/scrapers/`, so pages placed under `web/`
  would be destroyed on every build, breaking the "never wipe" guarantee and
  every previously-shared link. As a sibling it is preserved exactly like the
  generated `data/` dir, and there is no dist-wiping `clean` target.
- **`src/serve.py`** — in `translate_path`, route `/e/`, `/venue/`, `/browse`,
  `/this-weekend`, `/today`, `/sitemap.xml`, `/robots.txt` → the pages dir.
  **Requires `make svc-restart ENV=<env>`** after deploy.
- **`src/web/index.html`** — one footer link, "Browse venues" → `/browse`.
  (index.html is served `no-cache`, so no `?v=` bump needed for this.)
- **`data/{dev,prod}/site.json`** (new) — per-env `base_url` + `indexable`.
- **`Makefile`** — `build` must copy `src/pagegen/` and `data/<env>/site.json`
  into the dist (it currently copies only `scrapers/`, `serve.py`, `refresh.py`,
  `sources.json`, `venues.json`).
- **`src/scripts/test_pages.py`** (new) — regression tests.
- **`CLAUDE.md`** — document the pages artifact, the routing, and the per-env
  indexing rule.

## Testing

`src/scripts/test_pages.py`, in the style of the existing `test_dedupe.py` /
`test_schedule.py`:

- slugify is stable and collision-free for known tricky titles (unicode, `&`,
  emoji, very long titles, two events same venue+date)
- an event page contains its canonical, its JSON-LD, and the authoritative source
  link; the JSON-LD parses and its `startDate` carries the Eastern offset
- a past-dated page is rewritten to the stub, gains `noindex`, and re-running
  expiry over it is a no-op
- a `make build` between refreshes leaves existing pages intact (guards the
  sibling-directory choice above)
- `indexable: false` produces `Disallow: /` and per-page `noindex`
- venue pages are generated only for communities with upcoming events

Verification after deploy: generate on dev, `curl` a sample of each page type,
confirm the JSON-LD parses and `robots.txt` disallows; then on prod confirm the
sitemap lists the expected counts and the app's own behavior is byte-identical.

## Rollout

1. Implement, `make deploy ENV=dev`, `make svc-restart ENV=dev`, verify dev is
   `noindex` and pages render.
2. Promote sources, `make deploy ENV=prod`, `make svc-restart ENV=prod`.
3. Verify `calendar.astoria.app` in Google Search Console (DNS TXT in a
   Cloudflare zone already under this account) and submit `/sitemap.xml`.
4. Test a paste into a chat app to confirm the preview card shows the event's own
   title and description.
5. Check back in a few weeks: Search Console impressions by query tell you
   whether venue pages are earning the long tail, and that decides whether topic
   pages are worth adding.

Expected scale: ~240 event pages + ~40 venue pages + 4 fixed pages, all small
static files.

## Measurement

No instrumentation is needed. Both public hosts are orange-cloud CNAMEs through
the cloudflared tunnel, so all traffic is proxied and **Cloudflare zone analytics
already records it server-side** — path-level requests plus referrers, with no JS
beacon on the site (there is none in `index.html`, by design). Once these pages
exist, that yields per-page traffic for `/venue/…` and `/e/…` and shows whether
arrivals came from search or from a pasted link. Search Console covers the query
side.

Two caveats when reading those numbers:

- **Bot traffic is included**, and will dominate early — Googlebot crawling ~280
  new URLs registers as traffic. Use Cloudflare's bot-vs-human split rather than
  raw requests.
- **Outbound clicks are invisible.** The conversion that matters on a landing
  page is the click through to the venue's own event page, and zone analytics
  cannot see it. If that blindness becomes a problem, route the CTA through a
  counted `/go/<slug>` 302 (JS-free, shows up as a path hit). Out of scope for
  v1; the landing pages' CTA links directly.

## Explicit non-goals

- No change to in-app click behavior.
- No generated per-event preview images in v1. Pages reuse `og.png` but get real
  per-page `og:title`/`og:description`, which is what carries a paste. A Pillow
  card generator is a cheap follow-up if the previews feel flat.
- No topic pages until venue pages prove out.
- No RSVP, comments, or accounts.
- No new analytics instrumentation. See Measurement below — Cloudflare already
  covers what this feature needs.
