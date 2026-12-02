# Architecture

This document describes the components of the Astoria Community Calendar, how
data moves between them, and what the browser receives.

## Components

| Component | File(s) | Role |
|---|---|---|
| Registry | `data/<env>/sources.json` | Source of truth: categories, communities, fetch config, curated events, overrides |
| Refresh | `src/refresh.py` | Scrapes every source, dedupes, geocodes, writes the artifact, feeds and pages. No LLM. |
| Fetchers | `src/scrapers/*.py` | One module per source type. Each returns normalized events and a freshness signal. |
| Normalization and dedupe | `src/scrapers/normalize.py` | Event schema, date and time parsing, category mapping, dedupe passes |
| Geocoder | `src/scrapers/geocode.py` | Location string to lat/lng, bounded to the neighborhood |
| Retention | `src/scrapers/retain.py` | Keeps already-started events that a source has delisted |
| Page and feed generation | `src/pagegen/` | Landing pages, sitemap, robots.txt, `calendar.ics`, `calendar.rss` |
| Server | `src/serve.py` | Stdlib static server. Serves `web/`, `data/` and `pages/` from a built dist. |
| Frontend | `src/web/` | Single-page app that reads `communities.json` |
| Discovery (optional) | `src/discover.py` | LLM proposes new communities and adds them to the registry |
| Dupe tooling (optional) | `src/dupes_scan.py`, `src/dupes_job.py`, `src/dupes_gate.py` | LLM finds residual duplicates; a gated daily job fixes them |

## The three trees

The repository holds source. A build turns it into a self-contained runtime.

```
src/            shared code and the frontend (tracked)
data/<env>/     each environment's registry and caches (tracked)
dist/<env>/     built, served runtime (generated, gitignored)
```

`make build ENV=<env>` assembles `dist/<env>/`:

```
dist/<env>/
  refresh.py, serve.py      copied from src/
  scrapers/, pagegen/       copied from src/
  web/                      copied from src/web/
  sources.json              copied from data/<env>/
  venues.json, site.json    copied from data/<env>/
  data/                     generated: communities.json, feeds, reports, caches, logs
  pages/                    generated: landing pages, sitemap.xml, robots.txt
```

`build` uses `rsync --delete` for the code and web directories but never touches
`data/` or `pages/`, so a rebuild keeps the generated output. Pages live beside
`web/`, not inside it, for the same reason: a rebuild must not delete shared
URLs.

`src/scrapers/paths.py` resolves file locations for both contexts:

- **Runtime.** `refresh.py` and `serve.py` run inside `dist/<env>/` and resolve
  everything relative to themselves. No environment variable is needed.
- **Tooling.** Scripts such as `discover.py` and `verify_rules.py` run from
  `src/`. The Makefile sets `ASTORIA_BASE=data/<env>` (read and write the tracked
  registry) and `ASTORIA_DATA=dist/<env>/data` (send reports and scratch files to
  the dist, so `data/` only changes on purpose).
- **Geocode cache.** The refresh writes new pins to the tracked
  `data/<env>/venues.json` through `ASTORIA_VENUES`, so they survive rebuilds.

## Environments

Two environments run from one checkout:

| | dev | prod |
|---|---|---|
| Registry | `data/dev/` | `data/prod/` |
| Runtime | `dist/dev/` | `dist/prod/` |
| Port | 8780 | 8781 |
| Indexable | no (`robots.txt` disallows all) | yes |
| Favicon | violet variant | evergreen |

The code and frontend are shared, so `make deploy ENV=prod` ships whatever is in
`src/`. The only content that moves between environments is the registry:
`make promote-sources` copies `data/dev/sources.json` and `venues.json` to
`data/prod/`. Source changes are made and checked on dev first.

`site.json` is kept out of `sources.json` on purpose. Promotion copies the whole
registry, and a shared indexing flag would de-index prod.

## Refresh data flow

`refresh.py` runs these steps in order:

1. **Load** the registry and install curated venue aliases.
2. **Drop closed communities** (`"status": "closed"`) from the output.
3. **Fetch** every source in parallel. Six workers, one request at a time per
   host, at most two headless Chromium renders at once, and a 300-second
   deadline for the whole phase. A source that errors or times out is recorded
   and skipped.
4. **Classify** each result as `ok`, `empty`, `error`, `signal` or `manual` for
   the per-source report. Results are processed in registry order, so dedupe
   tie-breaking is deterministic.
5. **Merge** curated `manual_events` with scraped events. A community that
   scraped successfully loses its curated dated events; the live source wins.
6. **Dedupe and window.** Curated supersede rules and the exact-key pass run
   first. Dated events are then windowed to today through 10 weeks out
   (recurring rules are kept as rules), and the remaining passes run on what is
   left. See [deduplication.md](deduplication.md).
7. **Flood guard.** Each repeating series (same community and title) is capped
   at its 8 soonest instances.
8. **Enrich** missing start times from each event's own page (cached HTTP,
   JSON-LD first).
9. **Retain** already-started events from the last 7 days that a source has
   since delisted. An event that disappears before its start is treated as
   cancelled and dropped.
10. **Resolve locations and URLs** from curated `venue`, `location_overrides`
    and `url_overrides`.
11. **Geocode** locations not yet in the cache and commit cache growth.
12. **Stamp** `lat`/`lng` from the cache.
13. **Write** `calendar.ics`, `calendar.rss` and the landing pages. A failure in
    any of these is logged and does not fail the run.
14. **Write** `refresh_report.json`, `dedupe_report.json`, and finally
    `communities.json`, atomically, keeping the previous copy as `.bak`.

A failed run leaves the previous `communities.json` in place.

## The served artifact

`dist/<env>/data/communities.json` has the same top-level shape as the registry,
minus internal fields.

| Field | Description |
|---|---|
| `categories[]` | `{id, name, emoji, blurb, communities[]}` |
| `categories[].communities[]` | Community cards. `fetch` blocks are stripped. |
| `events[]` | Dated events sorted by date and time, then recurring rules |
| `generated_at` | Date of the run (`YYYY-MM-DD`) |
| `refresh` | `{ran_at, sources_ok, sources_empty, sources_error, sources_manual, events_scraped, events_published, events_retained, parser_problems}` |

Community fields the frontend reads: `name`, `url`, `platform`, `description`,
`tags`, `members`, `cadence`, `last_activity` (`{date, summary, where,
source_url, confidence}`), `discovery`, `unverified`.

Event fields:

| Field | Notes |
|---|---|
| `title` | Display title |
| `date` | `YYYY-MM-DD`. Absent on recurring rules. |
| `time` | `HH:MM` 24-hour, or null |
| `end` | Optional `HH:MM`. Present only when a source published a real end time. |
| `recurring` | Optional `{freq: "weekly" \| "monthly", byday: "Mon".."Sun", nth?}`. Expanded in the browser. |
| `community` | The host venue or group name |
| `category` | A category id |
| `url` | Where the event links to (the event's own page when possible) |
| `source_url` | Provenance |
| `location` | Free-text venue or address |
| `lat`, `lng` | Present only when geocoded |
| `confidence` | `high`, `medium` or `low` |
| `retained` | `true` on carried-forward started events. Audit only. |

Fields that start with an underscore are dedupe scaffolding and are removed
before the file is written.

## Caching

`serve.py` sets `Cache-Control` in three tiers so a CDN can cache aggressively
without serving stale data on a normal day:

| Request | Header | Effect |
|---|---|---|
| Asset with `?v=` (`.css`, `.js`, images, fonts) | `public, max-age=31536000, immutable` | Cached for a year |
| `/data/*` and generated pages | `public, max-age=300, stale-while-revalidate=60, stale-if-error=3600` | 5 minutes fresh; served stale for up to an hour only if the origin fails |
| Everything else (the HTML shell) | `public, max-age=60, stale-if-error=3600` | 1 minute fresh |

`index.html` references `style.css` and `app.js` with a `?v=` token on stable
file names. Any change to either file must bump that token, or browsers and the
CDN keep the old file for a year. A stale HTML shell is safe because the asset
it references always exists. `pagegen` reads the same token from `index.html`,
so the landing pages use the same stylesheet URL.

`serve.py` reads files on every request, so new data is live as soon as a
refresh finishes. Restart the server only when `serve.py` itself changes.

## Landing pages

`src/pagegen/` runs at the end of every refresh and writes to `dist/<env>/pages/`:

| Path | Content |
|---|---|
| `/e/<date>-<venue>-<title>` | One page per upcoming dated event, with schema.org `Event` JSON-LD |
| `/venue/<slug>` | Upcoming events and recurring rules at one venue |
| `/today`, `/this-weekend` | Lists for today and the coming Friday to Sunday |
| `/browse` | All venues |
| `/sitemap.xml`, `/robots.txt` | Per-environment. Non-indexable environments disallow everything. |

These pages serve inbound traffic from search and shared links. The app itself
still links each event straight to its source page.

Generation is additive. The directory is never wiped:

- A page whose date has passed becomes a `noindex` "this event has passed" stub.
- A future event that left the calendar (merged, renamed, cancelled) becomes a
  `noindex` "no longer on the calendar" stub. If it returns, the live page
  comes back on the next run.
- A venue with nothing current becomes a `noindex` stub.
- A page is rewritten only when its bytes change, so file mtime is the sitemap
  `<lastmod>`.

Recurring rules are described on venue pages ("every Tuesday, 8:00 PM"), never
expanded. Expansion lives only in `app.js`.

Scraped URLs only become links if their scheme is safe (`http`, `https`,
`mailto`, or site-relative). Third-party links carry `rel="nofollow ugc
noopener"`.

## Feeds

Both feeds are written by `src/pagegen/` from the published events.

- **`calendar.ics`.** Dated events become VEVENTs. Recurring rules become
  VEVENTs with an RRULE. Times are floating local time (America/New_York). The
  end time comes from `end` when present, otherwise start plus two hours.
- **`calendar.rss`.** One item per dated event, soonest first. Recurring rules
  are omitted.

Both are linked from `index.html` with `<link rel="alternate">` and from the
footer.

## What the server exposes

`serve.py` binds to `127.0.0.1` and expects a reverse proxy in front. It is a
`ThreadingHTTPServer`, so concurrent requests don't queue behind a slow one. It
serves:

- `/data/communities.json`, `/data/calendar.ics`, `/data/calendar.rss`. Any
  other path under `/data/` (reports, logs, caches) 404s rather than serving.
- The landing-page routes listed above, from `pages/`.
- Everything else from `web/`.

Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options:
DENY` and a `Content-Security-Policy-Report-Only` header. `translate_path`
refuses path traversal out of each root (a `..` or an absolute escape 404s
rather than resolving), and there are no directory listings.

Scraped text reaches two more trust boundaries: `make_event` in `normalize.py`
drops any event `url`/`source_url` whose scheme isn't `http`, `https` or
`mailto` (via `scrapers/util.py`'s `safe_href`) rather than publishing it, and
`pagegen/icsfeed.py`/`rssfeed.py` strip XML-invalid control characters out of
scraped titles before writing the feeds, so a garbled or hostile title can't
break `calendar.ics`/`calendar.rss`.
