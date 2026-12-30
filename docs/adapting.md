# Running this for another city

This project is built for Astoria, Queens, and it is not white-labeled. Place
names, coordinates, ZIP codes and some fetchers are written into the code. This
document lists every one of them so you can find and change them, and suggests
an order of work.

Most of the effort will be the source list, not the code. Expect the first
useful version of a new registry to take longer than every code change below
combined.

## What carries over unchanged

- The refresh pipeline: parallel fetching, per-source isolation, the report,
  windowing, retention, time enrichment.
- The generic fetchers: `ical`, `meetup`, `jsonld`, `linkedjsonld`,
  `squarespace`, `wixevents`, `fullcalendar`, `rendered`, `eventbrite`,
  `bookmanager`, `spothopper`, `aggregator`, `rss`, `reddit`, `framer`,
  `eventcalendarapp`, `wixbookings`, `sqsproducts`, `shopify`, `tildastore`,
  `manual`. Their geographic gates need your values (below).
- The dedupe passes, supersede rules and audits.
- The page generator, feeds and server, apart from names and URLs.
- The frontend, apart from text, map bounds and the suggestion form.
- The Makefile, environments and systemd setup, apart from unit names.

## Astoria-specific settings, by file

### Data (`data/<env>/`)

| File | What to do |
|---|---|
| `sources.json` | Replace everything. Keep the top-level keys and the category structure. Set `neighborhood` and `tagline`. Start with empty `manual_events`, `location_overrides`, `url_overrides`, `venue_aliases` and `dupe_supersedes`. |
| `site.json` | Set `base_url` per environment. `indexable: true` only for the public prod site. |
| `venues.json` | Start as `{}`. The refresh fills it. |
| `candidates.json` | Start as `[]`. |
| `venue_research.json` | Start empty, or keep the `_status_legend` and clear `venues`. |
| `dupe_review_queue.json` (dev) | Start as `[]`. |

### Time zone

Every date and time is interpreted in `America/New_York`. That is correct for
Philadelphia. For any other zone, change all of these together:

| File | Location |
|---|---|
| `src/scrapers/util.py` | `EASTERN = ZoneInfo("America/New_York")`, the single definition imported everywhere else (`normalize.py`'s `parse_date`/`parse_time`, `pagegen/render.py`'s schema.org start and end times, `pagegen/rssfeed.py`'s item dates) |
| `src/pagegen/icsfeed.py` | Writes floating local times; the docstring states the zone |

The browser renders times as given, without zone conversion.

### Geography

| File | Setting | Notes |
|---|---|---|
| `src/scrapers/geocode.py` | `BBOX` | South, west, north, east. Geocoder results outside it are rejected. Also biases both backends. |
| `src/scrapers/geocode.py` | `ANCHORS` | Sub-places that fall back to a parent place ("Astoria Pool" to Astoria Park). Replace with local parks and squares, or empty it. |
| `src/scrapers/geocode.py` | `_with_ctx` | Appends ", Astoria, Queens, NY" to a query unless it already mentions Astoria or Queens. Change both the check and the suffix. |
| `src/web/app.js` | `ASTORIA_BOUNDS` | Map frame on load and on day-chip changes, as `[[south, west], [north, east]]`. Usually slightly tighter than `BBOX`. |
| `src/scrapers/eventbrite.py` | `NEIGHBORHOOD_ZIPS` | Default ZIP gate for `eventbrite` and `bookmanager`. Per-source `zips` overrides it. |
| `data/<env>/sources.json` | `jsonld` `scope` blocks | Per-source ZIPs and location fragments |
| `data/<env>/sources.json` | `ig-events` `exclude` | Location fragments to drop |
| `src/scrapers/normalize.py` | `_STOP` | Stopwords for title matching include `astoria`, `queens`, `lic`, `nyc`, `ny`. Replace with your place names, so a shared "Philadelphia" in two titles is not counted as evidence. |
| `src/scrapers/normalize.py` | `_GEO_QUAL` | Trailing place words stripped from venue names for matching (`qns`, `queens`, `astoria`, `lic`, `long island city`, `nyc`, `ny`) |
| `src/scrapers/normalize.py` | Ordinal folding in `venue_key` | Folds "31 Ave" and "31st Ave". Harmless anywhere; most useful where streets are numbered. |

Update the tests that pin these values: the geocoder bounding-box tests, the
Eventbrite ZIP-gate tests and their fixtures.

### NYC-only and single-site fetchers

These will not work elsewhere. Remove their sources, and optionally the modules
and their entries in `FETCHERS` (`src/scrapers/__init__.py`), `EVENT_FETCHER_TYPES`
and `HEADLESS_FETCHER_TYPES` (`src/refresh.py`), and their tests.

| Fetcher | Why it is local |
|---|---|
| `nycparks` | NYC Parks' RSS feed, filtered by a list of Astoria and Long Island City park names (`SCOPE_PARKS`) and the word "astoria". A city parks department with a feed could use a fetcher modeled on it. |
| `nyccb` | Parses NYC community board calendar pages on nyc.gov |
| `socrates` | Written for one park's website |
| `ig-events` | Reads from [ig-parser](https://github.com/azlyth/ig-parser), a separate Instagram-extraction service on `127.0.0.1:3001`. To use it, run your own copy with your own handle list. Without it, leave this source out. The curator dedupe passes then do nothing, which is fine. |

### Categories

The nine category ids (`forums`, `chat`, `meetups`, `sports`, `neighborhood`,
`parks`, `arts`, `mutualaid`, `media`) are generic and can stay. If you add,
remove or rename one, change all of these:

| File | What |
|---|---|
| `data/<env>/sources.json` | `categories[].id`, `name`, `emoji`, `blurb` |
| `src/web/app.js` | `CATEGORY_COLORS`. Check contrast (see [frontend.md](frontend.md#category-colors)). |
| `src/discover.py` | `VALID_CATEGORIES` |
| `src/scrapers/normalize.py` | `CATEGORY_KEYWORDS` maps free-text categories from feeds to ids |
| `src/scrapers/aggregator.py`, `src/scrapers/igevents.py` | Default category `"neighborhood"` |
| `src/prompts/discover.md` | The category list the model chooses from |

### Names, text and branding

| File | What |
|---|---|
| `src/web/index.html` | `<title>`, meta description, `og:*` and `twitter:*` tags, canonical URL, `og:url`, `og:image` URL and alt text, the `WebSite` JSON-LD, feed `<link>` titles, the `<h1>`, the `.sub` blurb, footer text, the map's "Online & elsewhere" subtitle, the masthead SVG illustration |
| `src/web/index.html` | The About dialog. It is written in the first person by the Astoria maintainer, with his contact email and a link to his meetup. Rewrite it entirely. |
| `src/web/app.js`, `src/web/style.css` | Header comments only |
| `src/web/favicon.svg`, `favicon.dev.svg` | Icons |
| `src/scripts/build_og.py` | Generates `src/web/og.png`: eyebrow ("QUEENS, NEW YORK"), title, blurb and the masthead art. Edit, then run `python3 src/scripts/build_og.py`. |
| `src/pagegen/render.py` | `SITE_NAME`, `OG_IMAGE_ALT`, and "Astoria" in page titles, descriptions, links ("See everything on in Astoria") and the fallback `PostalAddress` (`addressLocality: "Astoria"`) |
| `src/pagegen/generate.py` | Headings for `/today` and `/this-weekend` |
| `src/pagegen/render.py` | `META_PREFIX` (`<!--astoria-meta`) and `PASSED_MARKER` are internal markers in generated pages. Renaming them is fine on a fresh install. |
| `src/pagegen/icsfeed.py` | UID domain (`@calendar.astoria.app`), `PRODID`, `X-WR-CALNAME`, `X-WR-CALDESC` |
| `src/pagegen/rssfeed.py` | `SITE_URL`, channel title and description |
| `src/serve.py` | Startup log line |

Search for remaining strings with:

```bash
grep -rniE 'astoria|queens|nyc|new york' src/ tests/ .claude/ systemd/ Makefile
```

### Contact details sent to other sites

One `USER_AGENT` string, defined once in `src/scrapers/http.py`, identifies the
bot to every site and service it calls: plain-HTTP fetches, headless Chromium
renders (`src/scrapers/headless.py` imports it for `browser.new_page`) and the
geocoder (`src/scrapers/geocode.py` imports it for Nominatim, whose usage policy
requires an identifying User-Agent). It contains the bot name and the project
URL. Replace both with your own before the first run.

### Link safety

`src/scrapers/util.py`'s `safe_href` is the one place that decides whether a
scraped URL is safe to put in an `<a href>` or a feed (allows `http`, `https`,
`mailto` and site-relative paths; rejects everything else, including
`javascript:`). Every fetcher and page generator that emits a link routes
through it. No change needed for a new city.

### Suggestion form

`src/web/app.js` posts the Suggest a source form to a specific Google Form. Set
up your own:

1. Create a Google Form with short-answer fields for name, link, kind, note and
   email.
2. Get the form's `formResponse` URL and each field's `entry.<id>` (use
   "Get pre-filled link" and read the URL).
3. Replace `GOOGLE_FORM_URL` and the `GOOGLE_FORM_FIELDS` map in `app.js`. Bump
   the `?v=` token.

Or remove the dialog and its three triggers (masthead button, footer link,
About dialog link).

### Service names and ports

| File | What |
|---|---|
| `Makefile` | `UNITS` and every `astoria-calendar-*` reference; default ports 8780 and 8781 |
| `systemd/*` | File names, `Description=` lines, `PORT=` |

The environment variables `ASTORIA_BASE`, `ASTORIA_DATA`, `ASTORIA_VENUES` and
`ASTORIA_NO_AUTOCOMMIT` are internal names. They can stay.

### LLM prompts and skills

| File | What |
|---|---|
| `src/prompts/discover.md` | Says "Astoria, Queens, NYC" throughout and gives Astoria-flavored search examples. Rewrite for your area. |
| `src/prompts/dupes.md` | Generic. No change needed. |
| `.claude/skills/curate/SKILL.md` | Mentions Astoria and Astoria examples throughout. Update them. |
| `src/curate_job.py` | `AGENT_PROMPT` names the Astoria, Long Island City and Sunnyside ZIPs as the scope. Rewrite for your area. |
| `src/dupes_scan.py`, `src/dupes_job.py`, `src/curate_job.py` | Pin a Claude model id. Update if that model is not available to you. |

## Suggested order of work

1. **Fork, set up, and run Astoria as-is.** `make setup`, `make deploy
   ENV=dev`, `make run ENV=dev`. Confirm everything works before you change
   anything.
2. **Change contact details.** The one `USER_AGENT` string. Do
   this before scraping anyone's site.
3. **Set geography.** Time zone if needed, `BBOX`, `_with_ctx`, `ANCHORS`,
   `ASTORIA_BOUNDS`, `NEIGHBORHOOD_ZIPS`, `_STOP`, `_GEO_QUAL`. Update the
   matching tests and run `make test`.
4. **Start a new registry.** Empty `data/dev/`, as listed above. Keep the
   categories unless you have a reason to change them. Set `site.json`.
5. **Add 10 to 20 sources** with clean feeds first (`ical`, `meetup`, `jsonld`,
   `squarespace`). Run `src/scripts/probe_venues.py` on candidate sites. Deploy and read the
   refresh report after each batch. See
   [sources.md](sources.md#adding-a-source).
6. **Add an aggregator** if your city has a neighborhood-wide calendar with an
   iCal feed. Put it after the venue sources so their own listings win
   dedupe.
7. **Add the long tail:** headless sources, then `manual` communities with
   recurring rules for regular nights.
8. **Fix pins and duplicates.** Work through unpinned events and
   `make check-dupes` as described in [operations.md](operations.md).
9. **Rebrand.** Text, About dialog, illustration, OG image, favicons, page
   generator strings, feed names. Bump `?v=`.
10. **Set up your form**, or remove it.
11. **Deploy.** Rename units if you like, `make install`, put a reverse proxy in
    front, then promote dev to prod. See [deployment.md](deployment.md).
12. **Optional: LLM jobs.** Rewrite `discover.md`, install and authenticate the
    Claude Code CLI, and enable the timers with `make dupes-install` and
    `make curate-install`. Run
    `make discover-dry` and `make dupes-job-dry` first.

## Things that may surprise you

- **Source order matters.** Earlier sources win dedupe ties. Venue calendars
  before aggregators.
- **Fetchers that span a region need gates.** An organizer that runs events
  citywide will flood the calendar unless its source has a ZIP or location gate.
- **A gate on one source is not a gate on another path.** If an organizer's
  events also arrive through an aggregator, check that path.
- **Recurring rules hide dated events.** A rule suppresses same-weekday
  scraped events at its community. Remove a rule once a real feed covers the
  schedule.
- **The geocode cache is committed by the refresh.** Expect frequent small
  commits to `data/<env>/venues.json`.
- **The headless fetchers use the system browser**, not one Playwright
  downloads. `src/scrapers/headless.py` looks for `chromium`, `chromium-browser`
  or `google-chrome` on `PATH`; set `CHROMIUM_PATH` if yours is somewhere else.
  `src/scripts/build_og.py` runs `chromium` from `PATH`.
- **Headless renders are the bottleneck.** On small hardware, keep
  `HEADLESS_LIMIT` at 2 and prefer any feed or JSON API over a render.
