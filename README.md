# Astoria Community Calendar

A self-refreshing calendar of community events in Astoria, Queens, plus a
directory of the groups behind them: civic orgs, venues, parks, clubs, mutual
aid, subreddits and local media. A Python pipeline reads a curated registry of about 320
groups and venues, scrapes the 130 or so that publish events on a schedule, removes duplicates, pins events on a map and writes one
JSON file. A static single-page app renders it. There is no database and no
application server.

Live site: **https://calendar.astoria.app**

## Features

- **Four views.** **List** (upcoming events by day, the default), **Calendar**
  (month grid), **Groups** (community cards with freshness and activity) and
  **Map** (events pinned at their venues, with day filters).
- **Category filters and search** shared across all views. Each category has one
  color, used on its filter chip, grid chip and list badge.
- **Landing pages.** Every refresh writes plain HTML pages for each upcoming
  event and venue, plus `/today`, `/this-weekend`, `/browse` and a sitemap.
  These exist for search engines and shared links.
- **Feeds.** `calendar.ics` for calendar apps and `calendar.rss` for feed
  readers, both regenerated on every refresh.
- **Suggest a source** form that posts to a Google Form.

## How it works

```
 data/<env>/sources.json        curated registry: communities, fetch config,
            |                   hand-written events and overrides
            v
 src/refresh.py                 deterministic, no LLM, runs every 6 hours
   fetch (parallel, polite) -> dedupe -> window -> geocode -> write
            |
            v
 dist/<env>/data/communities.json   + calendar.ics, calendar.rss
 dist/<env>/pages/                  + landing pages, sitemap.xml, robots.txt
            |
            v
 src/serve.py                   stdlib static server on loopback,
                                behind your reverse proxy / CDN
```

The core refresh is deterministic. Each source declares a fetcher type (iCal,
JSON-LD, Squarespace JSON, headless render with CSS selectors, and so on). One
broken site never stops a run; it shows up in a per-source report instead.

Three optional jobs use an LLM through the Claude Code CLI. **Discovery** looks
for new communities and adds them to the registry. The **dupe job** looks for
duplicate events the deterministic passes missed and proposes fixes behind a
test gate. The **nightly curate job** runs discovery, then has an agent verify
new finds, repair broken sources and rule on uncertain duplicates on dev; it
promotes to prod only if the tests and audits pass, and rolls back otherwise.
None of them runs inside the refresh, and the site works without them.

See [docs/architecture.md](docs/architecture.md) for the full picture.

## Prerequisites

| Requirement | Why |
|---|---|
| Python 3.11+ | Pipeline and server |
| `make`, `rsync`, `git` | Build and deploy targets |
| Chromium or Chrome | Headless fetchers. Playwright drives the system browser, found on `PATH` or set with `CHROMIUM_PATH` |
| systemd (optional) | Scheduled refreshes and long-running servers |
| Claude Code CLI, authenticated (optional) | Discovery, dupe and curate jobs only |
| Google Geocoding API key (optional) | Better geocoding; falls back to free Nominatim |
| [ig-parser](https://github.com/azlyth/ig-parser) (optional) | The one `ig-events` source reads events from this separate service on `127.0.0.1:3001`. It turns a list of Instagram handles into an events API and has its own setup. Without it that source reports an error on each run and everything else works |

## Quick start

```bash
make setup               # create .venv and install requirements.txt
make deploy ENV=dev      # build dist/dev/ and run a full refresh (a few minutes)
make run ENV=dev         # serve dist/dev on http://127.0.0.1:8780
make refresh-report      # per-source status: ok / empty / error / signal / manual
```

`make refresh ENV=dev` re-scrapes without rebuilding. `make help` lists every
target. Prod works the same way with `ENV=prod` (port 8781).

## Project layout

```
src/
  refresh.py          the deterministic refresh (phase 1)
  discover.py         LLM discovery of new sources (optional)
  dupes_scan.py       LLM duplicate finder, read-only (optional)
  dupes_job.py        daily self-healing dupe job runner (optional)
  dupes_gate.py       pure gate policy for the dupe job
  curate_job.py       nightly unattended curate job runner (optional)
  serve.py            dependency-free static server
  notify.py           optional status push for the dupe and curate jobs
  scrapers/           one module per fetcher, plus normalize.py (schema, date
                      parsing, dedupe), geocode.py, http.py, headless.py, retain.py,
                      util.py (shared stdlib helpers)
  pagegen/            landing pages, sitemap, robots.txt, ICS and RSS feeds
  scripts/            tooling: probe_venues, verify_rules, check_dupes,
                      check_links, geocode_venues, build_og
  prompts/            prompts for the discovery and dupe-scan jobs
  web/                the single-page app (index.html, app.js, style.css, Leaflet)
data/
  dev/, prod/         per-environment registry and caches (tracked)
tests/                offline unit and regression tests, with fixtures
systemd/              unit templates rendered by `make install`
.claude/skills/       Claude Code skills: /curate and calendar-dupe-check
docs/                 reference documentation
```

`dist/<env>/` is the built, served runtime. It is generated and gitignored.

## Configuration

Almost everything that changes day to day lives in `data/<env>/sources.json`:
which sources exist, how each is fetched, curated recurring events, and
location, URL and duplicate overrides. See [docs/sources.md](docs/sources.md).

Per-environment site settings are in `data/<env>/site.json` (`base_url`,
`indexable`). Secrets live in three optional, gitignored env files at the repo
root: `.geocode.env`, `.notify.env` and `.notify-curate.env`. See
[docs/deployment.md](docs/deployment.md#secrets-and-env-files).

## Testing

```bash
make test                # every test in tests/
make test-dedupe         # one suite (tests/test_dedupe.py)
make lint                # ruff (install requirements-dev.txt first)
```

Tests are offline. Fetcher tests run against saved fixtures in
`tests/fixtures/`. The dedupe suite includes no-over-merge safety cases; treat a
failure there as a blocker.

## Deployment

The reference deployment is one Linux host running two environments (dev and
prod) from the same checkout, each with its own systemd server and refresh
timer, behind a TLS-terminating reverse proxy and a CDN. `make install` renders
and installs the units and starts the servers and refresh timers. The LLM jobs
are opt-in (`make dupes-install`, `make curate-install`). See
[docs/deployment.md](docs/deployment.md).

## FAQ

**How do I add a source?**
Classify the site with `src/scripts/probe_venues.py --urls <url>`, add a
community with a `fetch` block to `data/dev/sources.json`, run
`make deploy ENV=dev` and check `make refresh-report`. The full steps are in
[docs/sources.md](docs/sources.md#adding-a-source).

**Why no database?**
The data is small (a few hundred events) and rebuilt from scratch on every run.
A JSON registry in git gives history, review and rollback for free. The served
artifact is a static file, which a CDN caches well.

**Does it need an LLM?**
No. The refresh, dedupe, geocoding, pages and feeds are all deterministic. The
LLM is used only by the optional discovery, dupe and curate jobs, and by the
`/curate` skill if you run it by hand.

**How do I run it for another city?**
Read [docs/adapting.md](docs/adapting.md). It lists every Astoria-specific
setting and where it lives.

**Why are some events missing a map pin?**
An event is pinned only if its location geocodes to a point inside the
neighborhood bounding box. Some sources publish no location, and some events
are online or have no fixed place. Curated `venue` and `location_overrides`
fill most gaps. See [docs/operations.md](docs/operations.md#geocoding).

**How often does it refresh?**
Every 6 hours (00:15, 06:15, 12:15, 18:15, with a few minutes of jitter). The
CDN holds the data for up to 5 minutes after that.

**How are duplicates handled?**
The same event often arrives from a venue, an aggregator and an Instagram
roundup. A chain of conservative passes in `normalize.py` merges them and keeps
the authoritative copy. Curated `dupe_supersedes` rules cover the rest. See
[docs/deduplication.md](docs/deduplication.md).

**Can I subscribe in my calendar app?**
Yes. Subscribe to `https://calendar.astoria.app/data/calendar.ics`. There is
also an RSS feed at `/data/calendar.rss`.

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data flow, environments, artifact schema, caching, pages, feeds |
| [docs/sources.md](docs/sources.md) | The registry schema, every fetcher type, overrides, adding a source |
| [docs/deduplication.md](docs/deduplication.md) | Dedupe passes, the LLM dupe scan, the daily dupe job, rule backlog |
| [docs/deployment.md](docs/deployment.md) | Make targets, systemd units, reverse proxy, secrets, promotion |
| [docs/operations.md](docs/operations.md) | Day-to-day upkeep: reports, curate, audits, geocoding, broken sources |
| [docs/frontend.md](docs/frontend.md) | The single-page app: views, routing, colors, map, design system |
| [docs/adapting.md](docs/adapting.md) | Running this for another city |

## License

MIT. See [LICENSE](LICENSE).
