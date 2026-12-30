# Sources

Everything the calendar knows about comes from one file per environment:
`data/<env>/sources.json`. This document describes its schema, every fetcher
type, the curation layers on top, and how to add a source.

Edit `data/dev/sources.json`, deploy dev, check the result, then promote to
prod (see [deployment.md](deployment.md#promoting-dev-to-prod)).

## Top-level structure

```json
{
  "neighborhood": "Astoria, Queens",
  "tagline": "...",
  "categories": [ ... ],
  "manual_events": [ ... ],
  "location_overrides": [ ... ],
  "url_overrides": [ ... ],
  "venue_aliases": { ... },
  "dupe_supersedes": [ ... ]
}
```

| Key | Purpose |
|---|---|
| `categories` | Ordered list of categories, each holding its communities |
| `manual_events` | Hand-curated events, one-off or recurring |
| `location_overrides` | Set an event's location by matching it |
| `url_overrides` | Repoint an event's link by matching it |
| `venue_aliases` | Map alternate venue names to one canonical name for dedupe |
| `dupe_supersedes` | Curated "keep this, hide that" duplicate rules |

`neighborhood`, `tagline`, `generated_at`, `checked_on` and `source` are
descriptive and pass through to the artifact.

## Categories

```json
{"id": "arts", "name": "Arts & Venues", "emoji": "...", "blurb": "...", "communities": [ ... ]}
```

The current ids are `forums`, `chat`, `meetups`, `sports`, `neighborhood`,
`parks`, `arts`, `mutualaid` and `media`. Ids are referenced in code as well as
here (colors, discovery validation, keyword mapping). See
[adapting.md](adapting.md#categories) before adding or renaming one.

Order in the file matters. Communities are fetched in parallel but processed in
file order, and several dedupe passes keep the first copy they see. Put
authoritative sources (a venue's own calendar) ahead of aggregators.

## Communities

```json
{
  "name": "Museum of the Moving Image",
  "url": "https://movingimage.org/",
  "platform": "web",
  "description": "One or two sentences for the card.",
  "tags": ["film", "museum"],
  "venue": "Museum of the Moving Image, 36-01 35th Ave, Astoria, NY 11106",
  "members": "...",
  "cadence": "...",
  "discovery": {"found_via": "...", "found_on": "2026-06-27"},
  "last_activity": {"date": null, "summary": "...", "where": "...", "source_url": "...", "confidence": "unknown"},
  "fetch": {"type": "ical", "url": "https://movingimage.org/events/?ical=1"}
}
```

| Field | Required | Notes |
|---|---|---|
| `name` | yes | Display name. Also the `community` value on its events. Must be unique. |
| `url` | yes | Link on the card |
| `platform` | yes | `web`, `reddit`, `discord`, `facebook`, `instagram`, `meetup`, `eventbrite` |
| `description`, `tags` | yes | Card text and search terms |
| `fetch` | yes | How to scrape it. See below. |
| `venue` | no | Address stamped onto this community's events that arrive without a location |
| `members`, `cadence` | no | Free text shown on the card |
| `discovery` | no | Provenance from discovery |
| `last_activity` | no | Curated freshness. A successful fetch overwrites it in the artifact. |
| `unverified` | no | Set by discovery on new finds |
| `status` | no | `"closed"` keeps the entry as a tombstone (so discovery will not re-suggest it) but drops it and its curated events from the site |
| `closed_on` | no | Date it closed, for the record |

A top-level `discovery_denylist` (`[{host, allow_paths?, reason, denied_on}]`) stops
discovery re-proposing a whole site that was reviewed and rejected (a deleted find leaves
no card behind for the name/url check to match). Subdomains are covered; paths under
`allow_paths` are not denied.

## Fetch blocks

Every community has a `fetch` block with a `type`. The type selects a module in
`src/scrapers/` through `FETCHERS` in `src/scrapers/__init__.py`.

Any fetch block may also set `fallback` to another type. If the primary returns
no events (empty or error), the fallback runs against the same block and wins if
it finds something.

### Feed and API fetchers (plain HTTP)

| Type | Use when | Config |
|---|---|---|
| `ical` | The site publishes a `.ics` feed (WordPress The Events Calendar: `?ical=1`) | `url` |
| `meetup` | A Meetup group (reads its public iCal) | `url` (group page), `exclude_titles?` (case-insensitive substrings to drop) |
| `jsonld` | Event pages or lists carry schema.org `Event` JSON-LD | `url`, `scope?` (see below) |
| `linkedjsonld` | A static list page links to detail pages that each carry Event JSON-LD | `url`, `link_pattern` (substring of the detail path) |
| `squarespace` | A Squarespace events or calendar collection (`?format=json`) | `url`, `filter?: {contains}` to narrow a multi-venue feed |
| `eventbrite` | An Eventbrite organizer page (`/o/<slug>-<id>`) | `url`, `zips?` |
| `bookmanager` | A Bookmanager indie-bookstore site | `url` (the `/events` page), `store_id`, `zips?` |
| `spothopper` | A SpotHopper restaurant or bar site | `spot_id` (from `spot_id=` in the site's links), `url` (the public events page) |
| `aggregator` | A neighborhood-wide iCal calendar listing many venues | `url`, `scope?` (same as `jsonld`). Each event is attributed to the venue in its `LOCATION`. |
| `nycparks` | The NYC Parks events RSS | `url`. Filtered to parks in scope (list in `nycparks.py`). |
| `nyccb` | An NYC community board calendar page on nyc.gov | `url`, `venue` (the full-board meeting room) |
| `eventcalendarapp` | The page embeds an Event Calendar App widget (`window.eventCalId`, `data-widgetuuid`). Reads its public JSON API. | `url`, `calendar_id`, `widget`, `home?` (a location substring meaning "our own room": blanked so the `venue` pins it) |
| `wixbookings` | A Wix site selling classes as Bookings services (`/service-page/<slug>`), no Wix Events app. Reads the site's own visitor APIs. | `url` (site root), `types?` (default `["CLASS"]`; courses and appointments stay out) |
| `sqsproducts` | A Squarespace STORE whose workshop products carry one variant per session date ("Sat 12/19/26 12:00pm-5:00pm"), or a dated line in the description | `url`, `exclude_titles?` |
| `shopify` | A Shopify collection of event products with the date typed into the title or description. Falls back to headless Chromium when the store refuses plain HTTP (429). | `url` (the collection), `exclude_titles?` |
| `curiousastoria` | The Curious Astoria guide's "More this month" cards. A curator: each pick is attributed to its host venue and links to the host's page. | `url`, `categories?` (e.g. `["make"]`), `category?` |
| `ig-events` | Events extracted from Instagram by a separate ig-parser service | `url` (that service's `/api/upcoming`), `curators?`, `exclude?` |
| `rss` | A blog or news feed. Freshness signal only, no events. | `url` |
| `reddit` | A subreddit. Freshness signal only, rate-limit aware. | `sub` |

### Headless fetchers (Playwright and system Chromium)

These render the page in Chromium. They are slow (10 to 15 seconds a page) and
limited to two at a time, so use them only when no feed or API exists.

| Type | Use when | Config |
|---|---|---|
| `rendered` | Any JS-rendered event list. Configured with CSS selectors. | See below |
| `fullcalendar` | The page uses the FullCalendar widget | `url` |
| `wixevents` | A Wix Events list (`/event-list`). Renders the list, then reads each detail page's JSON-LD. | `url` |
| `tildastore` | A Tilda store page selling classes with a "Date" option. Only timed options become events; self-guided drop-ins are skipped. | `url`, `exclude_titles?` |
| `socrates` | Socrates Sculpture Park's program list (site-specific) | `url`, `english_only?` |
| `framer` | A Framer or similar no-code page with "Month Day, time" stamps. Plain HTTP, not headless, but brittle. | `url` |

### Two channels for one venue: `also`

Any fetch block may carry `"also": [{...another fetch block...}]` for a venue that
sells through two channels with partial overlap (Mosaic of Ideas: its own Tilda class
page plus an Eventbrite organizer page). Each extra block runs as if it were the
source's own fetch, and an extra event is dropped when the primary already has one on
the same date at the same start minute, or with the same normalized title.

### `manual`

```json
"fetch": {"type": "manual", "reason": "Instagram only — login-walled"}
```

Not scraped. The card appears, and the community's curated `manual_events`
publish as-is. Use for login-walled sites, social-only groups, and venues whose
regular nights are best kept as recurring rules. Write down why in `reason`.

### `rendered` configuration

```json
"fetch": {
  "type": "rendered",
  "url": "https://oana-ny.org/events/",
  "item":  ".mec-event-article",
  "title": "h3.mec-event-title",
  "date":  ".mec-start-date-label",
  "time":  ".mec-start-time",
  "link":  ".mec-color-hover"
}
```

| Key | Required | Meaning |
|---|---|---|
| `url` | yes | Page to render |
| `item` | yes | Selector for each repeating event container |
| `title` | yes | Selector for the title, inside an item |
| `date` | one of `date` or `date_attr` | Selector whose text holds the date |
| `date_attr` | | Read the date from this attribute instead of text |
| `date_attr_sel` | | Read `date_attr` from a descendant matching this selector (for `<time datetime>` and similar). The time then comes from the same value. |
| `date_epoch` | | `date_attr` holds a Unix timestamp |
| `time` | no | Selector whose text holds the start time |
| `link` | no | Selector for the event's `<a>`. Default: the item's first same-site link, else the page URL. |
| `location` | no | Selector for a per-event venue. Without it, every event's location is the community name, which is wrong for a series that moves between venues. |
| `filter` | no | `{sel?, contains}`: keep only items whose text (or `sel`'s text) contains the string |
| `wait_for`, `min_count` | no | Wait until `wait_for` matches at least `min_count` elements. Use for AJAX lists that fill in after load. |

Prefer an ISO attribute over display text when both exist. Display text is
often in another time zone or lacks a year.

### Geographic gates

Some organizers list events outside the neighborhood. Four fetchers can gate
by place:

- **`eventbrite` and `bookmanager`** keep only events whose address ZIP is in
  the neighborhood set (`NEIGHBORHOOD_ZIPS` in `eventbrite.py`), unless `zips`
  overrides it. Fail-closed: an unparseable address is dropped.
- **`jsonld` `scope`**: `{"zips": [...], "contains": [...]}`. An event passes if
  its address ZIP is listed or its location contains any fragment. Fail-closed.
  Omit `scope` to keep everything.
- **`aggregator` `scope`**: the same block and rule as `jsonld`. An aggregator's
  neighborhood page can carry events from elsewhere in the borough. Write city
  fragments with their commas (`", Astoria,"`), since a bare `Astoria` also
  matches an Astoria Blvd address outside the neighborhood.
- **`ig-events` `exclude`**: a list of location fragments to drop. Fail-open,
  because that source spans every venue its accounts mention and an allow-list
  would drop real local events.

Dropped counts appear in the source's note in the refresh report.

A gate on one source does not cover another path to the same events. If an
organizer is gated on its website but also appears through an aggregator or
Instagram, check that path too.

### `ig-events` and `curators`

`ig-events` reads JSON from [ig-parser](https://github.com/azlyth/ig-parser), a separate service
that extracts events from Instagram posts. It lives in its own repository and
runs on the same machine. Which accounts it reads is set there, in its
`handles.txt`, not here. Each item it
returns has `title`, `dateTime`, `endTime?`, `eventUrl`, `location` (`{name,
address, city}`), `confidence` and `source` (the account handle). Events are
attributed to their host venue, not the Instagram account.

`curators` lists handles of accounts that re-post other people's events
(neighborhood roundup accounts). Dedupe prefers a group's own post over a
curator's copy. See [deduplication.md](deduplication.md).

## Curated events: `manual_events`

```json
{"title": "Free Pool Night at McLoughlin's", "time": "18:00",
 "community": "McLoughlin's Bar", "category": "meetups",
 "url": "https://www.mcloughlinsbar.com/weekly-lineup",
 "location": "McLoughlin's Bar, 31-06 Broadway, Long Island City, NY 11106",
 "source_url": "https://www.mcloughlinsbar.com/weekly-lineup",
 "confidence": "high",
 "recurring": {"freq": "weekly", "byday": "Tue"}}
```

- A one-off event has `date` (`YYYY-MM-DD`) and no `recurring`.
- A recurring rule has `recurring` and no `date`. `freq` is `weekly` or
  `monthly`. `byday` is `Mon` to `Sun`. Monthly rules add `nth` (`1` to `5`).
  "Last weekday of the month" (`nth: -1`) is not supported by the frontend's
  expansion; do not use it.
- `community` must match a community `name` exactly.
- If that community's fetcher returns events in a run, its curated events are
  dropped for that run. Curated events are a fallback for sources that did not
  scrape.
- A recurring rule suppresses scraped dated events at the same community on the
  same weekday within an hour that share a title word. Do not keep a rule for a
  schedule that a scraped source already publishes; the rule will hide the
  real, dated entries when they differ.
- Check the year when copying a published lineup. A weekday that does not
  match the date is the usual sign of last year's schedule.

`src/scripts/verify_rules.py` checks recurring rules against their venue pages.
See [operations.md](operations.md#verify-recurring-rules).

## Overrides

### `location_overrides`

```json
{"community": "Central Astoria LDC", "title_contains": "Batty Over Halloween",
 "location": "Astoria Park Great Lawn, Astoria"}
```

Sets `location` on matching events. Match keys: `community`,
`title_contains`, `url_contains` (substrings, case-insensitive). Every key given
must match. The first matching override wins and beats the community's `venue`
default. Use a street address; names alone often fail to geocode.

### Community `venue`

A fixed address on the community. Applied only to that community's events that
arrived with no location. Right for single-venue sources.

### `url_overrides`

```json
{"community": "31st Avenue Open Streets", "date": "2026-11-01",
 "title_contains": "Astoria Anime Fest", "url": "https://..."}
```

Repoints `url` and `source_url` on matching events. Match keys: `community`,
`date`, `title_contains`. Scope these tightly; they are for one-offs.

### `venue_aliases`

```json
{"Bohemian Hall & Beer Garden": "Bohemian Beer Garden"}
```

Maps a venue spelling to a canonical one for dedupe keying only. Display names
are unchanged. Use when two sources spell one venue differently and the built-in
normalization does not already fold them.

### `dupe_supersedes`

Curated duplicate rules: keep one listing, hide another while the keeper is
present. Documented in [deduplication.md](deduplication.md#curated-supersede-rules).

## Other files in `data/<env>/`

| File | Purpose |
|---|---|
| `venues.json` | Geocode cache: location string to `{lat, lng, source, name, verified}`, or `{lat: null, tried}` for a miss |
| `site.json` | `{base_url, indexable}` for page generation |
| `candidates.json` | Append-only log of discovery runs |
| `venue_research.json` | Backlog of venues and how scrapable each is, with a status legend |
| `dupe_review_queue.json` | (dev) Duplicate groups the dupe job deferred for a human |

## Adding a source

1. **Classify the site.**

   ```bash
   .venv/bin/python src/scripts/probe_venues.py --urls https://example.org/events
   ```

   The probe detects the platform and machine-readable calendar signals (iCal,
   RSS, Squarespace JSON, The Events Calendar, JSON-LD, FullCalendar) and
   recommends a fetcher. Full output goes to `venue_probe.json` in the dist's
   data directory.

2. **Read what the feed actually contains.** A valid feed can be the wrong one:
   a national organization's `.ics` may list events in other states. Check the
   location values before wiring it.

3. **Pick a fetcher.** In order of preference:
   - A feed or API: `ical`, `meetup`, `jsonld`, `linkedjsonld`, `squarespace`,
     `eventbrite`, `bookmanager`, `spothopper`, `aggregator`.
   - A JS-rendered list: `fullcalendar`, `wixevents`, or `rendered` with
     selectors. Add `wait_for` and `min_count` for AJAX lists, `filter` for a
     multi-venue calendar, `location` for a roving series.
   - Nothing machine-readable but a stable weekly schedule: `manual` plus
     recurring rows in `manual_events`.

4. **Add the community** to `data/dev/sources.json` in the right category. Put
   it before any aggregator that also carries its events. Add `venue` if all its
   events happen at one address.

5. **Deploy and check.**

   ```bash
   make deploy ENV=dev
   make refresh-report
   ```

   The source should show `ok` with an event count. An `empty` status comes
   with a note (for example `rendered but no events parsed (12 '.item' items;
   check selectors)`) pointing at what to fix.

6. **Check for new duplicates.** A new source that overlaps an existing one
   publishes duplicates immediately.

   ```bash
   make check-dupes ENV=dev
   make dupe-scan ENV=dev        # optional, needs the Claude CLI
   ```

   Fix what they find (see [deduplication.md](deduplication.md)).

7. **Check pins.** Look for the new source's events without `lat` in
   `dist/dev/data/communities.json`. Add a `venue` or `location_overrides` as
   needed. See [operations.md](operations.md#geocoding).

8. **Commit** `data/dev/sources.json` (and `venues.json` if it changed), then
   promote when ready.

If a site needs a new fetcher type, add a module to `src/scrapers/` exposing
`fetch(source, http) -> FetchResult`, register it in `FETCHERS`, add it to
`EVENT_FETCHER_TYPES` in `refresh.py` if it should produce events (and to
`HEADLESS_FETCHER_TYPES` if it renders), and add an offline test with a saved fixture in
`tests/`. Fetchers must not raise; return `FetchResult(error=...)` or
`FetchResult(note=...)` instead.

## Writing a fetcher: rules that matter

- **Time zones.** `parse_date` and `parse_time` in `normalize.py` convert
  zone-aware values to America/New_York. Some platforms stamp a local date with
  a fake UTC offset (SpotHopper's `event_date`, Bookmanager's local fields).
  Slice the date and read the local clock time separately for those.
- **Locations.** Emit no location rather than a wrong one. Curated `venue` only
  fills events that arrived without a location, so a bad scraped address blocks
  the fix.
- **Cancellations.** `called_off()` detects titles that start with
  CANCELLED or POSTPONED. Drop them.
- **Links.** Link each event to its own page when one exists, never to a site
  root or an aggregator.
- **Notes.** When a fetch returns nothing, say why in `note` (`0 VEVENTs`, `no
  Event JSON-LD`, `upcoming=0, past=12`). The note is how an operator tells
  "broken" from "nothing scheduled".
