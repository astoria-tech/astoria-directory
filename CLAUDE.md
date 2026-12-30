# astoria-directory

A public, self-refreshing **Astoria, Queens community calendar & directory** —
upcoming events plus a directory of community spaces (subreddits, Discord,
neighborhood/civic orgs, parks, mutual aid, arts venues, local media). Runs as **two environments off this one codebase**:
**dev** at https://calendar.ubbe.nyc and **prod** at https://calendar.astoria.app
(both on one host). See "Environments" below. Host-specific operations notes
(routing, monitoring, sibling services) live in a gitignored `CLAUDE.local.md`.

**Docs.** This file is internal agent context — history, gotchas, the "why" behind
choices. For the human-facing reference (no host specifics), see `docs/`:
[architecture.md](docs/architecture.md), [sources.md](docs/sources.md),
[deduplication.md](docs/deduplication.md), [deployment.md](docs/deployment.md),
[operations.md](docs/operations.md), [frontend.md](docs/frontend.md),
[adapting.md](docs/adapting.md). `docs/archive/` holds retired plans/specs.

**This repo is meant to be public (prepared 2026-12-02).** Everything tracked here,
this file included, is written for strangers to read. Keep out of tracked files:
secrets, personal email addresses, and facts about the production host (routing,
monitor ids, sibling services, privilege setup, local drop-ins). Those go in the
gitignored `CLAUDE.local.md`. The scraper `USER_AGENT` carries the project URL only,
no email. Test fixtures saved from other sites get any key-shaped string redacted
(`AIzaREDACTED`) before commit, or GitHub secret scanning flags the repo.

## What it is
- The site's name is **"Astoria Community Calendar"**, title-cased everywhere it
  appears: the `<h1>`, `<title>`, `og:title`/`og:site_name`, `twitter:title`, the
  `WebSite` JSON-LD (which is what finally stopped Google labelling this subdomain
  "Astoria Tech Meetup", inherited from the apex), and the home link `pagegen`
  writes into every generated page. It was styled all-lowercase until 2026-08-14 —
  keep the casing consistent if you touch any one of them.
- A **static** single-page app (`web/`) with a "Civic Institutional" design
  (white + whitespace, deep-evergreen primary, Source Serif 4 + Inter).
  **Color rule — one color per category, used everywhere; green means navigation.**
  Every category owns a hue, and every surface that represents a category wears it:
  the filter chip (pale tint at rest, solid fill when active), the month-grid chip
  (`.ev`), and the event row's badge (`.cat-tag`). So the filter row IS the legend
  for the calendar. **Each chip also carries a faded tally (`.chip-count`) and the
  chips are ORDERED by it, biggest first**, with All pinned in front. The shipped
  category order put Forums & Boards and Chat & Hangouts first — the only two with
  zero events — so the first two chips anyone tapped came back empty, and on a
  phone those were often the only two that fit before the `+` overflow. The count
  means "how many you'll get if you tap this", which depends on the view:
  **Groups counts communities, every other view counts events** (`categoryCounts`,
  `filterKind`), so crossing that line rebuilds and re-sorts the row. Those two
  categories aren't empty, they're empty *of events* — 3 and 2 groups respectively
  — so a single event-count order would bury them on the one tab where they belong.
  Counts deliberately ignore the search box: the number justifies the ORDER, and
  live facet counts would reflow the whole row on every keystroke. `.chip-count`
  uses `currentColor` at 0.6 opacity so one rule reads on both a resting chip and
  an active one filled solid.
  The only green left is the view tabs (`.tab.active`) — *where
  am I*, not *what is this*. `--sun` (`#e3a24c`, lifted from the masthead sun's
  `.art-sun` fill) is the neutral for chips with no category: the "All" chip and
  the map's day filters, both of which reach it through the `var(--cat, var(--sun))`
  fallback baked into every chip color-mix.
  **`CATEGORY_COLORS` in `app.js` is the single source for the palette.** JS writes `--cat`
  inline on each element; CSS only ever reads `var(--cat, …)`. `style.css` used to
  carry a parallel `--c-<category>` block in `:root` that **nothing read** and that
  had drifted from the real values — deleted 2026-08-15. Don't re-add a CSS copy.
  Constraints on editing `CATEGORY_COLORS`, both learned by breaking them:
  - Each color is a solid fill under **white** text on an active chip, so it needs
    ≥4.5:1 against `#fff` (luminance ≤0.183). `parks` and `neighborhood` were at
    4.15 and 4.48 and had to be darkened. Lowest headroom now is `forums` at 4.77.
  - Hues must stay visually distinct — this palette is a legend now. `forums` and
    `chat` were the *same* `#566a6f`, with `media` a hair off at `#5b6770`; they're
    now teal / rose / neutral-gray.
  - The `--sun` fallback is much lighter than the category colors, so anything that
    works for both needs checking twice: white on `--sun` is **2.2:1** (that's why
    `.chip.active` defaults to `--ink` and only `[data-cat]` chips opt into white),
    and the rest-state text mix is 60% rather than 68% because 68% put the "All"
    chip at 4.27:1 while every category sat above 7.5:1.
  **Four views**
  toggled in the masthead — **List · Calendar · Groups · Map**. The active tab is
  mirrored into `location.hash` (`#list`/`#calendar`/`#groups`/`#map`) by `setView`,
  so a view is linkable and survives a refresh; `hashchange` drives it back the other
  way (Back/Forward work), and an empty or unrecognized hash falls back to List. The
  deep-linked tab is applied at the END of `load()` so a `#map` landing has data to
  draw. A tab switch also **scrolls to the top** — gated on the view actually
  *changing*, so re-clicking the active tab doesn't yank you up mid-read and the
  first paint keeps whatever scroll the browser restored. Without it, clicking a day
  low in the calendar grid (or a "see on map" pin far down the list) dropped you into
  the middle of the destination view. The views:
  - **List** (default) — the "Upcoming events" list in date order, and the landing
    page: it's what most visitors actually come for, so it gets the front door
    (the month grid used to sit above it and was split off 2026-08-14). Each row is a flex
    `.event-row` = a link (`.event-open`, opens the event's own page) plus, **only
    when the event is geocoded**, a trailing **"see on map" pin button** (`.map-jump`,
    carries `data-lat/lng`). Clicking it switches to Map, and — resetting the day
    chip to "All" first if that pin is currently filtered out — flies to the venue and
    opens its popup (`jumpToMap`; `renderMap` keeps a `venueMarkers` "lat,lng"→marker
    lookup). The button is upcoming-list-only (gated on `!withDate`), so map popups /
    the online list never show it. An unpinned event has no button — which makes a
    recoverable-but-missing location a *visible* gap (see the `/curate` Phase-6 audit).
    **Today's finished events fold away.** Opening the list mid-afternoon used to
    mean scrolling past everything already over; today's passed events are now
    hidden behind a quiet `N earlier today` toggle (`.show-earlier`,
    `showEarlierToday`) sitting between the day band and the first upcoming event,
    so you land on the next thing on. **Only on the plain browse list** — a search,
    a category filter or a picked day expands everything, because at that point
    you're hunting something specific and hiding a match you asked for is wrong.
    Nothing finished today → no toggle; everything finished → the toggle still
    renders so the date band never sits over an empty gap.
    **An event still in progress stays live in its slot** (`eventOngoing()` in
    `app.js`): if a source published an end time (`e.end`) and now is between start
    and end, the event is NOT "passed" — it keeps its start-time position in the
    main list instead of folding into `N earlier today`, loses the `.past` dimming,
    and wears a green **"Happening now"** pill on its title. The `.when` column
    **keeps the start time as its anchor line** (the list sorts by start, so hiding
    it made the visible order look scrambled — 5/6/7/3 — the bug fixed 2026-08-30)
    with a small green `ends 10 PM` line stacked under it (`.event-row.now`, a
    faint green tint; `.when .ends`/`.ends-lbl`/`.ends-tm`). End times come from a few
    structured sources (iCal `DTEND`, JSON-LD `endDate`, **and ig-parser's `endTime`
    via `igevents.py`** — see the `end` field below); events without one behave exactly
    as before (start-time fold). Cross-midnight guard: an end clock at/behind the
    start (10 PM → 1 AM) is treated as ending the next day. Green is the app's
    navigation/live color — no new hue enters the category palette.
    The `.day-group` divs were opened and never closed until 2026-08-16, so all 37
    nested inside one another — "today's rows" wasn't expressible in the DOM and
    `.day-group .event-row:first-of-type` only worked by accident. They're real
    per-day containers now; keep them closed.
    **Layout invariant:** the "Upcoming events" heading, each day band (`.day-label`)
    and each `.event-row` all start on ONE left line — the wrap's content edge. The
    band and rows used to carry `margin: 0 -10px`, bleeding their backgrounds 10px
    further left; harmless while the grid sat above them, visibly crooked once the
    list stood alone. The band keeps *inner* padding (its edge holds the line, the
    date sits inside the fill) — don't reintroduce the negative margin to inset text.
    The row's trailing `.cat-tag` badge carries its category's `--cat` (see the color
    rule above). Note it is `display: none` below 700px (the `@media (max-width: 700px)`
    block), so it's invisible on a phone — if you're checking a badge change on a narrow
    screen and see nothing, that's why, and it cost a full deploy-and-purge cycle to
    work out once.
  - **Calendar** — the month grid alone (`#calendar-view`). Clicking a day selects it
    and **hands off to the List tab**, filtered to that day ("Show all upcoming"
    there clears it); clicking an already-selected day just deselects and stays on
    the grid. The grid is the one place every occurrence of a series shows — the
    List collapses each series to its next occurrence (`collapseSeries`).
    **The grid never grows taller than the screen** (it used to push the page past
    1700px, so the last week sat below the fold). `sizeCalendarGrid` measures what's
    left under the sticky toolbar + filter bar and writes it to `--cal-h`; the six
    week-rows split it via `grid-template-rows: auto repeat(6, minmax(0, 1fr))`, and
    `syncCalendarDensity` then measures a real chip to decide how many fit per cell,
    re-rendering once if the count changed (it converges, since cell height no longer
    depends on cell content). It budgets the "+N more" line's *actual* height rather
    than a whole chip slot — worth one extra event per cell. Recomputed on resize, on
    switching to the tab, and when the filter chips expand (that changes the sticky
    chrome's height).
    **Words or bars is measured, not a breakpoint.** `chipTextFits()` drops a real
    `.ev` probe carrying the shortest chip worth rendering (`CHIP_PROBE_TEXT`,
    "8 PM Trivia") into a cell and compares its width to the cell's content box, so
    chip padding, border and font all count. Too narrow → `.cal-grid.compact`, where
    every event still renders but as a 5px category-colored bar (the chip with its
    words removed) — filter a day to two events and you see exactly two bars.
    Crossover lands around a 90px cell (~680px viewport); the old hard
    `@media (max-width: 700px)` rule hid chips at 93px cells that fit ~12 characters.
    Compact spends every slot on a bar and emits **no "+N more"**: this replaced an
    event-count badge whose numeral was indistinguishable from the date. Compact is
    lifted during the probe (its styling hides the text being measured), and it uses
    `text-indent`, not `font-size: 0`, so the element keeps a real font-size to
    measure against. Two traps, both of which sheared the last week off:
    - It must be **`height`, not `max-height`** — `fr` tracks only divide a DEFINITE
      height, so under `max-height` the rows stayed content-sized and overflowed.
    - Any `min-height` on `.cal-cell` that exceeds the capped row height makes cells
      outgrow their track, and the grid's `overflow: hidden` clips them. The old
      wide-screen `min-height: clamp(118px, 16vh, 176px)` did exactly this; the base
      rule keeps only a low 48px floor for the moment before JS measures.
  - **Masthead** (shared by every view) carries a faded **copy-link mark**
    (`.copy-link`, `#copy-link`) beside the title, which copies `location.href` —
    so it copies the VIEW you're on (`/#map`, `/#groups`), not just the homepage.
    Click swaps the clipboard glyph for a check for 1.6s with an `aria-live`
    announcement; `navigator.clipboard` needs a secure context, so there's an
    `execCommand` fallback. It lives INSIDE the `<h1>` but absolutely positioned,
    and the h1 is `inline-block`, so **the title cannot shift** — there's a test
    asserting its box is pixel-identical to the pre-feature build.
    **Where the mark sits is measured, not a breakpoint** (`placeCopyLink`), because
    an inline-block h1's box behaves two opposite ways: with the title on ONE line
    (~430px+) the box shrinks to hug the text and centres, so the room is OUTSIDE
    it; with the title WRAPPED (small phones) a longest line wider than the
    available width makes the box fill the whole column and the slack is INSIDE it.
    A single anchor is therefore wrong half the time — `right: 4px` is right on a
    wrapped title and lands mid-word on an unwrapped one. So it tries outside, then
    `.inside`, then `.below`, re-measuring the real text rects each time, and
    re-runs on resize and after `document.fonts.ready` (both change the wrap).
    Beside-and-centred at 14 of 17 widths from 320–1920; 320/414/430 genuinely have
    no room (a single column-filling line, 0–9px of slack against a 23px icon) and
    fall back below. `.below` uses `-2em`, not flush to the h1's bottom, because
    `line-height: 1.04` is tighter than the font's natural extent so the text
    overflows its own box by ~4px and a flush anchor clipped the descenders.
    The masthead also carries a **"Last refreshed …" freshness label** (`#cal-updated`,
    `.masthead-updated`, `formatRefreshStamp` in `app.js`) — a subtle faint-gray line directly
    under the `<h1>` title, above the `.sub` blurb (moved there 2026-08-14 from its old
    spot beside the calendar's Today button). It prefers `refresh.ran_at` (date+**time**,
    e.g. "Aug 12, 6:18 PM" — reads as genuinely fresh since data rebuilds every 6h) and
    falls back to the date-only `generated_at` (the same field the footer's `#generated`
    shows). Date-only stamps are parsed by component, never `new Date("YYYY-MM-DD")`, to
    dodge the UTC-midnight day-shift. `.masthead-updated:empty` hides the line when no
    stamp is present.
  - **Map** — events plotted at their venues on a Leaflet + Esri "Light Gray Canvas"
    basemap (keyless light-gray Positron equivalent — base + labels overlay in
    `initMap`; **switched off CARTO's `cartocdn.com` Positron tiles 2026-08-30 when
    CARTO started gating that CDN behind an API key**, stamping tiles "API KEY
    REQUIRED"). Framed to Astoria (Queensboro Plaza → Con Ed plant, `ASTORIA_BOUNDS`
    via `fitBounds` on load and on day-chip changes — not `maxBounds`; panning and
    zooming are free after that). One count-pin
    per venue; popup lists that venue's events; day-filter chips (All / Today /
    Tomorrow / This Week) re-filter markers; coord-less events fall to an "Online &
    elsewhere" list. Leaflet is vendored self-hosted in `web/vendor/leaflet/`.
  - **Groups** — community cards with platform, members/cadence, the
    last-activity line (links its source), tags, and provenance. **No freshness
    badge** — the Unverified/Active/Recent/Quiet/Dormant pill was removed
    2026-10-11 at Peter's request ("we don't need those"); `communityFreshness`
    now only colors the activity dot. Don't bring the pill back.
- **The toolbar's About button** (`#about-open-nav`) sits beside the view tabs and
  opens the existing About `<dialog>`. It keeps `.tab`'s button reset but lives
  **outside** `role="tablist"` and carries **no `role="tab"`** — it opens a dialog
  rather than switching a view, and a `tab` role promises a tabpanel that doesn't
  exist. Keep it out. The dialog binds **every `[data-about-open]` trigger** (this
  button + the footer link), so adding a third entry point is a data attribute, not
  more JS.
  **It is one step DOWN from the view tabs** (`.tab-about`) — but the step is made of
  **layout, never typography**. It shipped wearing plain `.tab`, pixel-identical to
  List/Calendar/Groups/Map, and read as a fifth piece of primary navigation. A first
  demotion pass also shrank the type (500 vs 600, 0.92rem vs 1rem); **that was reverted** —
  four identical tabs plus a fifth item in smaller, lighter type reads as inconsistent
  typography, not as hierarchy. **Its font now matches the tabs exactly** (Inter,
  1rem, 600, 1.5) and the sweep asserts every computed font property is equal to
  `#tab-calendar`'s. Don't reintroduce a size/weight step. What carries the demotion:
  - a hairline `::before` **separator** marking it as off the tablist — at full weight
    this is doing most of the work (with it removed, About is essentially
    indistinguishable from a fifth tab; measured, not guessed),
  - **no pill at rest** — the tabs own the pill shape — and **hover is an underline**,
    not the tabs' filled pill, so the affordance stays visibly different from
    "switch the view"; `:focus-visible` is the usual green ring,
  - **one small color step**: `#6a6e65` at **5.21:1** on white, against the tabs'
    `--muted` at 6.83:1. Don't "just use `--faint`": it's **3.38:1**, under the 4.5:1
    AA floor this project enforces on the category chips, and 16px/600 is under the
    18.66px-bold large-text exemption. On its own this cue is nearly invisible; it is
    a garnish on the separator, not a substitute for it.

  Two things any restyle has to preserve, both asserted by the sweep:
  - **The 42px box.** `padding: 8px 10px` at 1rem/1.5 matches `.tab`'s own box, so it
    stays on the tabs' baseline and clears a 40px touch target. The `≤500px` block
    **restates** `.tab-about`'s padding (`8px 8px`) because `.tab { padding: 8px 9px }`
    there has equal specificity and comes later — that band is where the group is
    tightest, so About keeps a hair less inline padding than the pills.
  - **It must not get WIDER than 78.3px**, the widest ladder-verified state (About
    wearing a plain `.tab`, commit `a9530f6`). The separator is absolutely positioned
    so it costs no layout width; only its 4px margin does, and the 10px inline padding
    (vs the tabs' 14px, which exists to give the pill shape breathing room About no
    longer has) pays that back: **70.3px**, i.e. 8px under the ceiling and narrower
    than `a9530f6` at *every* width in the sweep. Growth past that ceiling is what
    re-breaks the 441–496 band, so the sweep's width check is against `a9530f6`, not
    against HEAD.
  Below 389.98px the separator is hidden and the margin zeroed — down there About
  trails the search input rather than the tablist, so the rule would point at nothing.
  A fifth pill is more than the toolbar can hold on a phone, so its width behavior
  is a **three-step ladder, each step measured** (`.tabs-group` and `.tabs` are
  `flex-shrink: 0`, so anything that doesn't fit CLIPS rather than squeezing —
  every one of these was a real clipped-off-screen About):
  - **≤640px** the search takes its own full-width row. This was 440px when the
    toolbar held four tabs, and About broke it: above the threshold `.toolbar-inner`
    is `nowrap` and `#search` bottoms out at 54px (`min-width: 0` zeroes the content
    box; its 38+14px padding and border remain), so a one-row toolbar needs
    group 416 + gap 14 + 54 = 484px of content box. **441–496px scrolled the page
    sideways by up to 55px** — no common phone width sits there, so it passed a
    spot-check at 390/414/430/440/1280 and only a 4px-step sweep caught it. Sweep
    the whole range, not the device list.
  - **≤500px** the pills tighten to `padding: 8px 9px`, `gap: 4px`. Not 10px: at
    10px the group is 2px wider than the content box at 390, which only *looked*
    fine because the overhang spilled into the wrap's padding.
  - **≤389.98px** About moves to the **end of the search row** (`.tabs-group` goes
    `display: contents` so the tabs, About and the search all wrap independently;
    `order` puts About after the input). It can't stay on the tab row at all —
    at 320px the four tabs alone are 282px of the 288px available, and no
    tightening fits five pills. It uses that row's dead right end rather than
    wrapping to a third line, which keeps the sticky toolbar at two rows (113px,
    unchanged) instead of three (161px) — 48px that would otherwise come straight
    out of `--cal-h` on the smallest screens — and leaves the search input's left
    edge on the wrap's content line.
- Content is built from two files (registry → served artifact):
  - **`data/sources.json`** — the **registry / source of truth**, edited by hand or
    by `discover.py`. `categories[].communities[]` carry the curated fields
    (`description`, `tags`, `members`, `cadence`, `discovery`, `last_activity`) plus
    a **`fetch`** block telling `refresh.py` how to scrape that source. Fetcher
    types (modules in `scrapers/`):
    - `meetup` — Meetup per-group iCal (optional `exclude_titles`: case-insensitive
      substrings to drop listings a group keeps up but isn't running — Mindful
      Astoria's "*PAUSED UNTIL FURTHER NOTICE*" sit; and its fail-closed mirror
      `include_titles` for a citywide group with one Astoria session — Shut Up & Write!
      NYC keeps only its "[Astoria, Queens]" listing; test `make test-meetup`); `ical` — generic .ics / WordPress
      `?ical=1` (The Events Calendar, e.g. MoMI); since 2026-12-01 it **expands recurring
      series** (RRULE/RDATE, EXDATE dropped, RECURRENCE-ID overrides applied, TZ-aware) via
      `recurring-ical-events` over today..+10wk (`fetch.expand_weeks`); single VEVENTs
      are still read in full, and the two are split by UID so nothing comes back twice
      (a key-matching dedupe doubled Trash Club's Google feed); `rss` — blog/news feeds
      (freshness); `reddit` — subreddit .rss; `jsonld` — schema.org Event data,
      with an optional **`scope`** gate (`{zips?, contains?}`) for an organizer
      whose listings run wider than the neighborhood — Astoria Music Collective's
      AllEvents feed also carries its Manhattan bookings. `zips` mirrors the
      `eventbrite` gate, but plenty of feeds omit the ZIP (AllEvents writes
      "38-40 29th Street,New York, New York"), so `contains` matches a venue/street
      fragment instead; either passing keeps the event. **Fail-closed** like
      eventbrite, so a newly-booked venue is excluded until someone widens the
      scope rather than an out-of-neighborhood event slipping onto the calendar —
      the dropped count goes in the source's note so a `/curate` pass sees it.
      Gating lives in `fetch()`, NOT `harvest()`, which `wixevents`/`eventbrite`
      reuse; omit `scope` and nothing is filtered;
      `squarespace` — `?format=json` events collection (reads an `upcoming`
      array, or falls back to a calendar collection's combined `items` keeping
      future dates; an optional `fetch.filter.contains` narrows a multi-venue
      booking feed to one venue, e.g. Jazz Generation's calendar → DiWine).
    - `aggregator` — Astoria-wide event-calendar iCal (events.qns.com),
      attributing each event to its host venue. Takes the same fail-closed
      **`scope`** gate as `jsonld` (`{zips?, contains?}`, reusing `jsonld._in_scope`):
      QNS filed Queens County Farm Museum's "Halloween on the Farm" (Floral Park, no
      ZIP) under its Astoria page on 2026-10-22, so the QNS source keeps only events
      with a neighborhood ZIP or a `", Astoria,"` / `", Long Island City,"` city
      fragment (with the commas, so an Astoria Blvd address in East Elmhurst doesn't
      pass). Every local event in that feed carries a ZIP; test `make test-aggregator`; `nycparks` — NYC Parks events RSS
      filtered to Astoria parks; `framer` — parses rendered HTML on Framer/no-code
      sites (Our House Queens).
    - `ig-events` — pulls the sibling **ig-parser** service (`127.0.0.1:3001
      /api/upcoming`, a Go service that OCR/LLM-extracts events from Astoria
      Instagram accounts — Astoria Live, We Heart Astoria, single venues). Like
      `aggregator`, it attributes each event to its **host venue** (from the event's
      `location`), never to the IG handle — the handle is provenance in `url`. Cross-
      source dedupe then folds anything we already scrape directly (an aggregator is
      a source of venues, not a group). Loopback-only; both run on the same host.
      An optional **`exclude`** list (location fragments) drops events from a tracked
      account that also plays outside the neighborhood — Astoria Music Collective
      runs a Herald Square / Greeley Plaza summer series alongside its Astoria
      residencies, and three Manhattan shows reached the calendar the day that
      handle was added. **`exclude` is fail-OPEN, the inverse of `jsonld`'s `scope`
      allow-list**, and the asymmetry is deliberate: `scope` guards ONE organizer's
      feed, where the in-scope venues are knowable, while ig-events spans every venue
      every tracked handle mentions, so an allow-list there would be unmaintainable
      and would silently drop real Astoria events. Name what to exclude.
      A sibling **`exclude_cities`** whole-matches ig-parser's structured `city`
      (also fail-open): @astoriachess re-posts Manhattan community events that come
      back with city "New York" and share no fragment you could name in advance
      (2026-10-03, four reached the calendar). Test `make test-igevents`.
      **The wider lesson:** a geographic gate on one fetcher does NOT cover a second
      path to the same events. The `scope` gate was already filtering AMC's Manhattan
      bookings out of its AllEvents feed when the identical events walked in through
      ig-events. After adding a handle to `ig-parser/handles.txt`, re-check what it
      publishes, not just that it publishes.
    - Headless (Playwright → system Chromium; see `scrapers/headless.py`): `socrates`
      + `fullcalendar` (QED's FullCalendar widget) + `rendered` — a generic
      configurable render-and-parse fetcher (CSS selectors for item/title/date/
      time/link/**location** in the `fetch` block; date-from-attribute incl. unix
      epoch and, via `date_attr_sel`, from a descendant such as `<local-time
      datetime>`; plus a keyword filter — see the full key list under Layout).
      Used for Q-Center (EventON), OANA (Modern Events
      Calendar), Astoria Park Alliance (Squarespace summary). Add a JS site with
      config, not code. `wixevents` — for **Wix Events** widgets (Raising Astoria):
      the `/event-list` is JS-rendered with no feed/JSON-LD, but each
      `/event-details/<slug>` page has a clean schema.org Event JSON-LD, so it
      renders the list to collect detail URLs, then fetches each (cheap cached HTML,
      no render) and reuses `jsonld.harvest` — the socrates list→detail pattern.
      An event whose registration is **external** (Luma, Eventbrite) has no detail
      page at all, so the fetcher also reads every listed event from the widget's
      embedded `wix-warmup-data` JSON (title, UTC start/end, venue, registration
      link); Raising Astoria's whole October list was one such event and read as a
      broken parser until 2026-10-03.
      `linkedjsonld` — the same list→detail pattern WITHOUT the render, for static
      sites (Webflow: Grove 34) whose list page links per-event pages that each
      carry Event JSON-LD; config `{url, link_pattern}`, links each event to its
      own page (authoritative over aggregator copies, which dedupe onto it).
      It is also the answer for **ticketing hosts with a per-organizer page**:
      a Humanitix `/host/<slug>` page (Culture Lab LIC, Redeemer Concert Series)
      or a ma.to venue page (Pancakes Records, since ma.to stopped inlining event
      data on 2026-11-14) links each event's own page, and each of those carries
      Event JSON-LD. A form submission that links ONE ticket page usually has a
      host page behind it: wire that, so later events arrive on their own.
      `eventbrite` — an **Eventbrite organizer** (`/o/<slug>-<id>`) list→detail
      fetcher (Brolly Dating): regexes the `/e/…-tickets-<id>` links out of the org
      page's embedded server data (not anchors), fetches each event page, and reuses
      `jsonld.harvest`. Because organizers run events citywide, it applies a
      **neighborhood ZIP gate** — keeps only events whose address ZIP is in
      Astoria/LIC/Sunnyside (`{11101,11102,11103,11104,11105,11106,11109}`, override
      per-source with `fetch.zips`), **fail-closed** on an unparseable location. A
      text match on "Astoria" would miss them (Eventbrite writes "Queens, NY 11105").
      Config `{url, zips?}`; test: `make test-eventbrite` (offline fixtures).
      **Cancelled/postponed events are dropped** (2026-12-15): Eventbrite keeps the page
      and the organizer listing up with a badge, and only JSON-LD `eventStatus`
      (`https://schema.org/EventCancelled` / `EventPostponed`) says so. Counted in the note.
      `bookmanager` — for **Bookmanager** indie-bookstore sites (Astoria Bookshop),
      whose /events SPA has no feed or JSON-LD and no per-event anchors. Reads the
      platform's public JSON API over plain HTTP (no render) so each occurrence
      links to its own `/events/<id>` page with real end times; offsite events
      outside the neighborhood ZIPs are dropped (same gate as `eventbrite`). Set
      the shop's address as the community `venue` so in-store events pin.
      Config `{url, store_id, zips?}`; test: `make test-bookmanager`.
      `spothopper` — for **SpotHopper** restaurant/bar sites (Sac's Place). Their
      `/entertainment` page has no feed and no JSON-LD — `probe_venues.py` calls it
      `custom/unknown, manual` — but the platform backs it with a public JSON API,
      `spothopperapp.com/api/spots/<spot_id>/events`. The spot id is on the venue's
      own site (its reserve/menu links carry `spot_id=`). Config `{spot_id, url}`,
      where `url` is the public page events link to (SpotHopper has no per-event
      pages); test: `make test-spothopper`. Prefer it over a `rendered` pass: the
      HTML heading is "Friday August 21st" with **no year**, and this is plain
      cached HTTP instead of a scarce headless Chromium slot.
      **Date trap:** `event_date` looks tz-aware but isn't — it's the venue's LOCAL
      day stamped midnight-`+00:00`, so Eastern-converting it publishes everything a
      **day early**. The fetcher slices `YYYY-MM-DD` and takes the clock off the
      separate local `start_time`; `test_spothopper.py` fails loudly if anyone
      "simplifies" that back into `parse_date(event_date)`.
      It also emits **no location on purpose** — the linked spot's address is
      un-hyphenated ("3511 35th Avenue", which doesn't geocode) and its lat/lng is
      stale (Sac's still points at its old Broadway & 29th storefront). Since
      `resolve_locations` only fills events that scraped WITHOUT one, emitting that
      address would *block* the curated `venue` and leave the pin missing. Set
      `venue` on the community instead.
      `nyccb` — for an **NYC community board calendar** (`nyc.gov/site/<board>/
      calendar`), where the board's year of meetings is hand-maintained HTML: an
      `<h3>` per section, then `<p>`s of `<br/>`-separated dates. Config
      `{url, venue}` — `venue` is the full-board room, curated because the page
      states it only in prose; committee meetings emit **no location** (the page
      never says where they sit, and a wrong one would block `resolve_locations`).
      Test: `make test-nyccb` (offline fixture of the real page).
      **Never re-derive these dates from the prose.** CB1 sat on `manual` with a
      curated `{monthly, Tue, nth: 3}` rule because the page says the board meets
      "the third Tuesday of each month" — and nine of its ten published 2026-27
      dates are. September 2026 is not: the board meets Tue the **22nd** (the 4th)
      at **6:00 PM**, not the 15th at 6:30, so the site sent people to a locked
      hall. Boards shift meetings around holidays and room bookings and never
      update the prose. Parse the list; treat the prose as decoration.
      Deleting that rule was **half the fix** — `suppress_recurring_dups` drops a
      dated event a recurring rule covers (same community, same weekday, times
      within an hour), so a surviving rule silently eats the scraped Sep 22 row.
      The parser also handles three hand-maintained-HTML quirks that are live on
      the page: a CANCELLED meeting is **struck through, not deleted**; an
      **empty** strikethrough sits mid-list as an editing scar (drop it naively
      and two dates fuse into one unparseable line); and "(HS)" holiday markers
      are glued onto dates. Finally, the page prints a weekday beside each date
      and **contradicts itself four times** (e.g. it calls 2027-04-08 a Tuesday;
      it's a Thursday). We publish the printed DATE and surface the conflict via
      `weekday_mismatches` in the fetch note — guessing which half was meant is
      how this source broke in the first place.
      These headless renders dominate refresh time (capped at `HEADLESS_LIMIT=2`
      concurrent Chromium) but need no LLM.
    - **`exclude_titles`** is a shared convention, not a meetup-only key: meetup,
      rendered, tribe, squarespace, queenslibrary, fullcalendar and ical all take
      it (case-insensitive substrings, dropped count in the source's note). Use it
      for listings nobody can attend: QED's FullCalendar room rentals ("Private
      event", all linking one placeholder page) and Astoria Center of Israel's
      enrolled Hebrew School classes. Excluding at the fetcher beats a supersede.
    - **`title_fixed`** (`rendered` only, 2026-11-30) publishes a fixed title instead of
      the scraped one. Better Astoria's cards title each meeting with a guest-speaker
      line, so it publishes "General meeting" (Peter's call). `rendered` also keeps a
      link's meaningful query string now (`clean_url` drops only tracking params), and
      `eventbrite` reads a recurring series' `nextAvailableSession`.
    - `momaps1` / `sculpturecenter` (2026-11-28) — per-venue plain-HTTP fetchers; neither
      site has a feed or JSON-LD. PS1: upcoming programs page -> each `/en/events/` page,
      date from the hidden stamp, time from the visible text (stamps are hand-entered;
      robots.txt bars the calendar's `?day=`/`?month=` views). SculptureCenter: the
      Upcoming grid -> each event page; off-site (often Manhattan) programs kept only
      inside the neighborhood ZIPs. Both pin via the community `venue`.
    - **Shop- and widget-based class fetchers (2026-12-19, from six "Suggest a source"
      forms):** `eventcalendarapp` (Astor Apiaries — the Event Calendar App widget's
      public JSON API), `wixbookings` (Astoria Art Center — a Wix site with Bookings
      services but no Wix Events app: visitor token from `/_api/v1/access-tokens`, then
      `bookings/v2/services/query` + `calendar/v3/events/query`; CLASS services only, so
      enrolled COURSEs stay out as before), `sqsproducts` (Home Ec NYC — a Squarespace
      STORE, sessions are product variants), `shopify` (Château le Woof — event
      products; the store 429s plain HTTP from the first request, so it falls back to
      headless Chromium) and `tildastore` (Mosaic of Ideas' own class page). All five
      read shop-typed dates through `scrapers/sessions.find_sessions`, whose one job
      beyond parsing is the YEAR-LESS date: a store keeps last month's sold-out
      "Wed 11/4" variant, and naive inference publishes it as 2027-11-04. It resolves to
      the nearest year and rejects a date whose stated weekday doesn't match. Tests:
      `tests/test_shopstores.py`.
    - **`fetch.also` (2026-12-19)** runs extra fetch blocks for one community and folds
      their events in, dropping an extra copy at the same date + start minute or the same
      normalized title. Mosaic of Ideas is `tildastore` + `also: eventbrite`: the studio's
      own page had 8 dated classes Eventbrite didn't, Eventbrite 3 the page didn't.
      Self-guided drop-in products (every weekend, no fixed time, or "self-guided" in
      the description) are studio hours and are skipped.
    - **Curious Astoria is wired as a curator (2026-12-19), reversing the 2026-12-04
      `manual` call at Peter's request** (a form asked for all its "Make" picks).
      `curiousastoria` attributes each pick to its host venue, links the host's page,
      takes a full address from the card's Google Calendar link and stamps
      `_ig_source="curiousastoria"`; `refresh.ig_curators` lists that name, so
      `prefer_primary_over_curator` drops a pick the host lists itself under another
      title at the same venue + minute. First run: 14 Make picks, 13 folded into the
      hosts' own copies, 1 survived (AlterWork Studios' portrait drawing, a venue we
      don't otherwise carry). That ratio is the point: it fills gaps, nothing more.
    - **QED (`fullcalendar`) links keep `?event=<local ISO>`** — Evey sells a recurring show
      from one product page; the bare page is undated. Date/time come from that stamp.
    - **Queens Public Library is `manual` (2026-11-28):** its WAF resets our identifying UA
      on every path and robots.txt disallows `/search/`; there is no feed. We don't
      disguise the bot. The `queenslibrary` fetcher now fails loudly on the wall; re-enable
      it (moving to the allowed `/calendar?…` URL) only if QPL allow-lists us.
    - **Q-Center is `linkedjsonld`** over `lgbtnetwork.org/event-location/lgbt-network-
      queens-lgbt-center/`. The EventON `/calendar/` covers the whole Long Island network
      for the current month only, so it ran out of Queens events late each month.
    - `manual` — not scraped; curated fields + recurring rules pass through. Used
      for login-walled sites and the venue long-tail whose weekly fixtures
      (trivia, classes) live as recurring rules in `manual_events`.

    A community may carry **`"status": "closed"`** (a permanently-closed venue):
    `refresh.py` keeps it in `sources.json` as a tombstone — so `discover.py` won't
    re-suggest it — but drops it from the served artifact entirely (no card, no
    scrape, and its `manual_events` are filtered out). Add `"closed_on"` for the date.

    A top-level
    **`manual_events[]`** holds hand-curated events that always survive a refresh.
    **Gotcha — check the YEAR of a curated lineup:** a whole Central Astoria block
    turned out to be the 2025 season ported onto 2026 month-days (landing on the
    wrong weekdays, shadow-duplicating the real series the NYC Parks feed already
    scrapes). Weekday math exposes it: "every Thursday starting July 10" only holds
    in one year. Prefer a scraped feed over curated copies of the same series.
    The same weekday math catches typos in organizers' emails: "Thursdays, Jan 7 to
    Feb 13" (2027) ends on a Saturday; their own page said Feb 11. Trust the page.
    **Far-future dated events are fine to add now.** The refresh only publishes the
    next ~10 weeks (`WINDOW_WEEKS`), but a dated `manual_events` row beyond that
    simply waits in `sources.json` and appears on its own once the window reaches
    it. No reminder or re-entry needed.
  - **`data/communities.json`** — the **served build artifact**, produced by
    `refresh.py`. Same shape the front-end reads: `categories[].communities[]` (with
    refreshed `last_activity`, `fetch` blocks stripped) + top-level **`events[]`**.
    One-off events have a `date`; recurring ones carry a `recurring` rule
    (`{freq:"weekly"|"monthly", byday, nth}`) expanded client-side by `app.js`.
    Each event: `title, time, community, category, url, location, source_url, confidence`,
    plus an **optional `end`** (`"HH:MM"`) — added by `make_event` only when a source
    publishes a real end distinct from the start (iCal `DTEND`, JSON-LD `endDate`,
    and ig-parser's `endTime` mapped in `igevents.py`), so most events omit the key
    entirely rather than shipping a null; and an **optional `retained: true`** on an
    already-started event carried over from the previous artifact because its source
    delisted it (`scrapers/retain.py`) — audit-only, the frontend ignores it.
    Powers the List view's "Happening now" state and a real `DTEND` in the outbound
    iCal feed (`pagegen/icsfeed.py` uses it when present, else the fixed 2-hour fallback).
- Served by **`serve.py`** — dependency-free stdlib HTTP server (no venv/pip),
  loopback `127.0.0.1:8780`. (The scrape/refresh pipeline uses a venv; serving does not.)
  Three-tier `Cache-Control` so Cloudflare's edge caches the heavy assets without
  serving stale content for long on a normal day, yet survives a ~1h origin/internet
  outage. The short fresh TTLs are the everyday-freshness guarantee; `stale-if-error`
  is layered on so the edge serves the last-good copy for ~1h ONLY when the origin
  errors: `/data/*` (json/ics/rss) → `public, max-age=300, stale-while-revalidate=60,
  stale-if-error=3600` (**5 min fresh** — refreshed every 6h *and* on manual fixes,
  so a short TTL keeps it near-fresh while absorbing bursts; a blanket 1h *fresh* TTL
  here was the recurring "still seeing the old data" bug — `stale-if-error` avoids that
  because it only kicks in on origin failure); a **versioned** asset (requested with
  `?v=…`, e.g. `style.css?v=20260705`) → `public, max-age=1y, immutable` (edge HIT,
  no origin round-trip; already survives an outage as-is); the HTML shell →
  `public, max-age=60, stale-if-error=3600` (moved off `no-cache`: a positive
  max-age GUARANTEES Cloudflare stores a fresh entry it can then serve stale during
  an outage — `no-cache` may leave nothing storable; 60s ≈ instant propagation, a new
  `?v=` still appears within a minute). Serving a stale shell is safe because it
  references CSS/JS by `?v=` on STABLE filenames, so the immutable asset always
  exists (unlike content-hashed-filename sites).
  **Deploy discipline:** because versioned assets are immutable, any change to
  `src/web/{style.css,app.js}` MUST bump the `?v=` token in `src/web/index.html` —
  else edge/browsers keep serving the old file. The frontend is unified (one
  `src/web/`), so a single bump serves BOTH envs. (Sending `no-cache` on the assets
  was the earlier fix for stale CSS; the `?v=` scheme supersedes it and restores
  edge caching.) Currently `?v=20261011a`.
  **Seasonal layer (winter, added 2026-12-19, live on dev + prod the same day):**
  `src/web/seasonal.css` (`?v=20261219b`, its own token) holds every seasonal rule,
  each scoped to `html.winter`; `index.html` sets `class="winter"` on `<html>` and
  carries two winter-only SVG groups in the masthead art (`.art-snow` caps on the
  trees + a snow bank, `.art-lights` along the bridge arch, `.art-xmas` a small
  Christmas tree with a star) plus a masthead `.snowfall` div and a page-wide
  `.page-snow` overlay (fixed, `z-index: 900`, `pointer-events: none`, faint).
  Those are `display: none` without the class, so **turning winter off = drop the
  class** (or the `<link>`); nothing in `style.css` or `app.js` changed. Touches:
  frosty page/masthead wash, a strand of tiny lights under the top rule, paler low
  sun, CSS-only snowfall in the masthead (stilled under `prefers-reduced-motion`),
  a holly ring on today's date in the month grid, a frosted footer edge. The
  category palette is untouched.
  **Category-chip clamp gotcha:** `.chips` shows ONE row until the `+` expands it,
  and its `max-height` is written as `calc(0.82rem * 1.5 + 14px + 4px)` — the chip's
  own box math (font-size × the inherited `line-height: 1.5`, + 12px padding + 2px
  border), plus 4px of padding (cancelled by a negative margin) so `overflow: hidden`
  doesn't clip `--shadow-sm`. **Don't "simplify" it back to a flat pixel value**: a
  hardcoded `33px` was 0.7px short of the real 33.7px box and quietly shaved the
  bottom border off every pill at every screen size. `syncFilterToggle` decides
  whether to show `+` from `scrollHeight` vs `clientHeight`, so the padding must stay
  matched by the negative margin or the toggle mis-detects.
  **Self-check the frontend with Playwright** — the scrapers' venv already has it
  (`.venv/bin/python`, driving `/usr/bin/chromium`). Screenshots only prove
  rendering; for tab/scroll/alignment behavior, drive real clicks and assert
  geometry. Watch the preconditions: the Calendar view is only ~1630px tall, so a
  `scrollTo(0, 1800)` clamps and a naive "did it scroll back to top" assertion
  passes vacuously.

## Environments — source → build → deploy (dev / prod)
Two environments off one codebase via a **build/deploy pipeline** — the *same flow*
for dev and prod, no promotion asymmetry (except copying data sources, below).

**Repo = source (tracked), in two trees:**
```
src/           shared source: code (serve.py, refresh.py, discover.py, scrapers/,
               scripts/, prompts/) + the UNIFIED frontend web/{…}
data/<env>/    each instance's file-DB: sources.json  venues.json
               candidates.json  venue_research.json   (nothing throwaway)
```
**`dist/<env>/` = built + served runtime (gitignored):** `make build ENV=<env>`
assembles it = copied code (`serve.py`, `refresh.py`, `scrapers/`) + `src/web/` +
that env's `sources.json`/`venues.json` + generated `data/` (communities.json,
caches, reports, `.bak`). The services run from here.
```
make deploy ENV=dev      # build dist/dev + refresh — the uniform "make it live"
make deploy ENV=prod     # SAME flow for prod
```
- **dev** → https://calendar.ubbe.nyc (`:8780`); **prod** → https://calendar.astoria.app
  (`:8781`). Each dist is self-contained and independent.
- **No `ASTORIA_ENV`.** `serve.py`/`refresh.py` run *inside* a dist and resolve
  `./web`+`./data` relative to their own location. `src/scrapers/paths.py` splits
  `CODE_ROOT` (where code lives: `src/` for tooling, `dist/<env>` at runtime),
  `BASE` (the file-DB), and `DATA` (generated output). Dev **tooling** (`discover`,
  `verify-rules`) sets `ASTORIA_BASE=data/<env>` (read/write the file-DB) +
  `ASTORIA_DATA=dist/<env>/data` (generated output → dist, keeping `data/`
  pristine), then you deploy. The Makefile wires this — you rarely set it.
- **The frontend is unified (`src/web/`).** Both envs build from the same web
  source; there is no per-env web and no `promote-web`. Edit once, `make deploy
  ENV=dev` to preview, `make deploy ENV=prod` to publish.
  - **One deliberate per-env exception: the favicon.** So the installed dev PWA is
    tellable from prod at a glance, `src/web/favicon.dev.svg` (a violet recolor of
    the evergreen `favicon.svg`, `#15543b`→`#3f2a63`) is overlaid onto
    `dist/dev/web/favicon.svg` by the `build` target's `if [ "$(ENV)" = "dev" ]`
    step; both envs then `rm` the stray `favicon.dev.svg` so it never ships on its
    own. Don't "simplify" this into `src/web/` directly — a unified `favicon.svg`
    would recolor prod too. Violet is the dev tint. Existing home-screen installs keep the old icon until re-added.
- **Data lives only in `dist/` (untracked).** The repo is source; commit `src/` +
  `data/`, never generated data.
- **Add dev data sources → prod** (the one cross-env content copy):
  ```bash
  make promote-sources     # data/dev/sources.json -> data/prod (shows diff)
  make deploy ENV=prod     # then commit data/prod/sources.json
  ```

## Run
```bash
make deploy ENV=dev      # build + refresh dev (or ENV=prod)
make run ENV=dev         # serve one env's dist locally (ports auto 8780/8781)
make refresh ENV=dev     # refresh the deployed dist's data (what the timer runs)
make refresh-report      # last per-source diagnostics for that env's dist
```

## Deploy
- The files in `systemd/` are TEMPLATES — `@REPO_DIR@`/`@USER@`/`@HOME@` get filled
  in at render time. `make render-units` (alias `make units`) renders them into a
  dir for inspection without installing; `make install` does that render AND copies
  the result into `/etc/systemd/system/`.
- `make install` (sudo) — builds both dists, renders + installs the systemd units,
  and starts both servers + the refresh timers: `astoria-calendar-dev` (:8780),
  `astoria-calendar-prod` (:8781), `astoria-calendar-{dev,prod}-refresh.timer` (6h).
  **The dupes and curate timers are opt-in since 2026-12-30** (`make dupes-install`,
  `make curate-install`), so a fresh instance without the `claude` CLI gets no failing
  nightly jobs and no unattended promotion it didn't ask for. The production host has
  both enabled. (The dev-discover timer is not enabled; discovery runs inside curate.) Each service runs from `dist/<env>/`.
  `make reinstall` re-renders + re-copies units + restarts; `make svc-restart ENV=…`
  restarts one server (**only needed when `serve.py` itself changed** — content/data
  are read live).
- **Never stop a server with `pkill -f serve.py` / `kill $(pgrep -f serve.py)`.**
  Another service on the host runs a script with the same name, so a name-matched
  kill takes several servers down at once. Stop a specific one with
  `sudo systemctl stop astoria-calendar-<env>` (or `make svc-restart ENV=<env>`).
  The units ship `Restart=on-failure`; the production host overrides that locally
  (see `CLAUDE.local.md`).
- **Public** through a reverse proxy and a CDN tunnel; the routing lives outside
  this repo (see `CLAUDE.local.md` and docs/deployment.md).

## Refresh the data — two-phase pipeline
```bash
make setup          # one-time: create .venv + install requirements.txt
```

**Phase 1 — deterministic refresh (frequent, no LLM).** Reads `sources.json`,
scrapes each source with its declared fetcher (`scrapers/`), refreshes
`last_activity`, merges scraped events with curated `manual_events` (a live scrape
**supersedes** that community's curated events), **dedupes across sources** (an
aggregator's copy of an event we already have from its host is dropped),
**flood-guards** repeating series (caps one community+title series), windows to the
next ~10 weeks, **carries forward already-started events** (below), and atomically
writes `data/communities.json` (with a `.bak`).

**Already-started events are carried forward (`scrapers/retain.py`, `RETAIN_DAYS = 7`).**
The refresh rebuilds from scratch, and Meetup / Squarespace / ig-parser and friends
delist an event the moment it starts — so until 2026-09-07 a 10 AM event was simply
gone at the 12:15 run (prod that day: 11 events dated today at 06:17, 9 at 12:18; the
7:30 AM run and the 10 AM Toddler Tunes had vanished). The fix gives the refresh a
memory: it reads the artifact it served LAST run (`previous_events()` → `COMMUNITIES`) and,
after the dedupe chain, `retain_started()` carries over every dated event that (a) has
already started by run time — dated before today, or today with `time <= now`, a
timeless event counting as started once its day arrives; (b) is within the rolling
7-day window; and (c) has no fresh match by `(normalize_title, date)`. Fresh copies go
first through `merge_retained` (re-applied supersedes, `dedupe_title_date`,
`prefer_primary_over_curator`, `dedupe_fuzzy`) so a source that still lists the
event always wins, and a venue listing delisted at start time beats a curator
roundup still re-posting it under another title (MoMI, 2026-10-03). **An event that disappears BEFORE its start is still dropped** —
sources archive started events but delete cancelled ones, and that asymmetry is the
whole heuristic; don't loosen it. Carried events are stamped `retained: true` (audit
only; the frontend ignores it) and chain run to run because the previous artifact
includes them. Logged as `retained N …`, counted in `refresh.events_retained`. Missing
or unreadable previous artifact → no memory, never a failed run. Downstream: the list
is today-onward so it never shows past days, the month grid's dimmed past cells now
fill in for the last week, `/today` lists everything that happened today, the iCal
feed carries a week of history, pagegen only writes pages for today-onward events
(past ones are stubbed by `expire_past`, no oscillation), and the dupe jobs only look
at today-onward. Tests: `make test-retain` (`tests/test_retain.py`).

**Dedupe (normalize.py) — ten conservative, deterministic passes** (Phase 1;
aggregators like ig-parser/Astoria Live produce near-dups the old exact key missed):
`dedupe` on `event_key` = **venue-suffix + subtitle-aware** normalized title + date +
**geo-normalized** community. The title strips a trailing "… at &lt;venue&gt;" only
when it names the community *and* a trailing "| tagline" subtitle; the community drops
a trailing borough qualifier (`QNS`/`Queens`/`Astoria`/`LIC`/`NYC`) — all keying-only,
never display — so a flyer's "Friday the 13th Part II | 45th Anniversary" at "SingleCut
Beersmiths QNS" folds onto the venue's own "Friday the 13th Part II" at "SingleCut
Beersmiths" on the same date. Community-scoped, never cross-venue. `suppress_recurring_dups`
drops a **dated** event covered by a **recurring** rule (same venue + weekday==byday +
times within an hour + shared significant title token — e.g. an IG "Trivia Tuesday" into
the venue's weekly rule); `dedupe_title_date` collapses same-title+date aggregator copies
across venues; `dedupe_subset` collapses a **subset-title** copy within the same
venue+date+time (an aggregator's truncated "Summer Spin" onto MoMI's own "Summer Spin
Series"), keeping the fuller title — **except across sources, where source order wins**
(2026-12-15): refresh.py stamps each event with an internal `_src_rank` (its source's
position in sources.json, curated `manual_events` at -1), and when the two copies carry
different ranks the earlier one is kept even if its title is shorter. CODE Astoria's own
NYE page lost to events.qns.com's longer-titled copy until then; `dedupe_fuzzy` (the Phase-2 pass) collapses the same
event surfaced under **numeral/descriptor-variant** captions — "Friday the 13th Part 2
Screening" vs "…Part II | 45th Anniversary" at the same venue+date+time — when the
significant title tokens overlap strongly (**≥3 shared AND the smaller title ≥60%
contained**), keeping the fuller title. That triple guard (same venue+date+time) plus
the ≥3-shared floor keeps it from merging two genuinely different simultaneous events
("Kids Art Class" vs "Kids Music Class" share only {kids, class}); `dedupe_primary` is the
one **venue-AGNOSTIC** pass — it collapses the same event listed by BOTH a group and its
host venue (e.g. the book group's own "Astoria Feminist Book Group — Women Without Men"
vs Q.E.D.'s calendar's bare "Astoria Feminist Book Group") by stripping a trailing
"— / : / | subtitle" and requiring the remaining significant tokens to be **identical and
≥3** — so only distinctive multi-word names match (generic ones fall below the floor) and
two differently-named events can never merge. **Across venues it also needs both start
times present and within 60 min** (2026-10-22, `_primary_times_ok`): "night" is a
stopword, so "Halloween Costume Party" at one bar and "Halloween Costume Party Night" at
another key identically, and the branch had no time check at all. A missing time does NOT
match here (stricter than `times_close`'s wildcard); same venue, no time check. Against
that day's dev report it undid neither of the branch's two merges (both same-minute).
Keeps the fuller title. Its second branch (2026-10-22) folds a cross-venue **subset** title at the same exact minute when the smaller title has ≥4 significant tokens (QPL vs the festival's own Eventbrite; a bare "fest" keys as "festival"). `dedupe_same_source`
collapses two events from the **same social PERMALINK** (instagram.com/p/, facebook events)
at the same venue+date+time — extraction variants of one IG post the LLM read two ways;
restricted to permalinks because a shared calendar URL (MoMI's ical reuses one url for
every film) must never merge two same-time screenings. `dedupe_same_account` catches
the case `dedupe_same_source` misses: the SAME Instagram account posting the SAME
happening twice under DIFFERENT permalinks (two separate posts, same venue + date +
exact time) — keyed on the internal `_ig_source` handle instead of the permalink,
with the same exact-minute + same-venue guard, keeping the fuller title.
`dedupe_curators` then catches TWO DIFFERENT curator accounts (`fetch.curators` on
the ig-events source — We Heart Astoria, Astoria Live) each paraphrasing the same
happening in their own roundup: same venue + date + exact minute, plus a name bridge
(≥2 shared significant tokens or a run-together-name match, since neither copy is
authoritative so the usual ≥3-token floor is relaxed), keeping the fuller title.
`prefer_primary_over_curator` is the one pass keyed on PROVENANCE rather than similarity:
ig-parser reads both curator accounts (`fetch.curators` on the ig-events source —
We Heart Astoria, Astoria Live, which re-post other people's events) and primary
accounts (a group posting its own). When a curator and a primary describe the same
happening at the identical venue+date+MINUTE, the curator's LLM-paraphrased title
usually falls below the >=3-token merge floor, so it shipped twice; here a >=2-token
bar is justified because the extra evidence is provenance, and the exact-minute
requirement keeps a busy venue (an open street running yoga AND a zine club) from
collapsing. The curator's copy is dropped; the primary's survives even when the
curator's title is longer. `igevents.py` carries the handle in an internal
`_ig_source`, and refresh.py strips all leading-underscore fields before writing the
artifact. Community/venue
normalization (`venue_key`) drops a parenthetical "(@handle)" and a borough qualifier so
"SingleCut Beersmiths (@singlecutqns)", "… QNS", and "…" all key the same, AND folds
numbered-street ordinals so "31 Ave Open Street" == "31st Ave Open Street" (Astoria is
almost all numbered streets, and that one spelling difference silently disabled every
venue-scoped pass — it shipped a triple). `significant_tokens` additionally emits the alphabetic
run of a mixed alphanumeric word ("grove34" -> {grove34, grove}) so an official
"Grove34 5year Anniversary" overlaps an aggregator's "Grove 34 5 Year Anniversary Show";
both are keying-only and strictly ADDITIVE — stripping ordinals from titles or splitting
instead of augmenting would drop "13th"/"45th" below the length floor and break the
Part II / 45th Anniversary merge (a test catches exactly that). The EQUALITY
keys (`normalize_title` output + `venue_key`) additionally join digit-adjacent spaces so
"Grove 34" == "Grove34" and "5 Year" == "5year" — deliberately NOT applied to
`significant_tokens`, where fusing "the 13th"/"Part II | 45th" into garbage tokens would break
the subset/fuzzy overlap passes. **Authoritative-over-aggregator priority is source
ORDER:** `dedupe_title_date` keeps the FIRST copy, and events are classified in
sources.json order — so a venue's own source (e.g. Grove34 in `arts`) beats the IG
aggregator (in `media`) and the official event-page link survives the merge. Every merge is
logged to **`data/dedupe_report.json`** ({method, dropped, kept}) — the audit trail.
**Timezone gotcha (fixed, keep it fixed):** `parse_date`/`parse_time` Eastern-convert
tz-aware datetimes AND tz-aware strings — a JSON-LD `"…T01:00Z"` for a 9 PM ET show
must land on the ET date, not the UTC one.
**Second showings sit out the chain (2026-11-28).** `split_second_showings` sets aside a
row with the same venue, title, date and SOURCE PAGE (source_url minus query) as an
earlier row but a different start time — QED's 6pm + 9:15pm open mic, 3AM Theatre's
matinee + evening — and refresh adds them back after `merge_retained` (which re-runs
title+date and would eat them again). Same-page is the safety: a curated 7:00 row and a
scraped 7:30 copy still merge. `cap_series` counts DATES, not rows. `check_dupes` skips
`is_second_showing` pairs so the dupe job doesn't re-merge them.
**That covers dated rows only.** Two weekly `manual_events` rules at one venue on the same
weekday merge if their titles match (`event_key` has no time in it; `collapseSeries` in
app.js and the iCal UID don't either). Give the later one its own words BEFORE the venue:
"Drag Brunch, Second Seating at Kween" (2026-12-23). "Drag Brunch at Kween (second
seating)" still merged, because the venue-suffix strip drops everything after "at Kween".
**Handled elsewhere, not by dedupe:** the same event listed in two *languages* (Socrates'
bilingual MexFest EN/ES pages) is dropped at the source via the socrates fetcher's
`english_only` flag — safer than a cross-language title merge (the fuzzy pass's
containment floor deliberately won't merge EN/ES, since the titles overlap <60%).
`tests/test_dedupe.py` is the regression check (incl. no-over-merge safety).
Per-source failures are isolated — one dead site never aborts the run.
The headless fetchers need a system Chromium (`headless.CHROMIUM`: `CHROMIUM_PATH`,
else `chromium`/`chromium-browser`/`google-chrome` on PATH, else `/usr/bin/chromium`); `.venv/bin/python -m playwright install-deps` is not needed (we use the
system browser). Refresh takes ~3 min end-to-end (dominated by the headless
renders); the systemd timeout is 600s (below).
```bash
make refresh        # run phase 1 now (.venv/bin/python refresh.py)
```

**Concurrency & politeness (`fetch_all` in `refresh.py`).** Sources are fetched
**in parallel** across distinct hosts (a `ThreadPoolExecutor`, `FETCH_WORKERS=6`),
but **never two requests to the same site at once** — a per-host lock (keyed on the
`fetch.url` netloc, falling back to the fetcher type so all-meetup / all-reddit
serialize) keeps us polite and spreads load rather than slamming anyone. Headless
Chromium renders are additionally capped by a semaphore (`HEADLESS_LIMIT=2`) because
each browser is ~300–400MB on a small host. Results are collected then **classified in the
original source order**, so cross-source dedupe tie-breaking stays deterministic —
output is byte-identical to the old sequential loop. This cut cold-cache refresh
from ~4–5 min (which was blowing past the old 300s timeout, killing ~4/5 prod runs)
to ~3 min with far less variance. Fetchers never raise, so one bad site can't sink
the pool; the shared `Http` session is safe because same-host calls are serialized
and urllib3's pool + the cookie jar are internally locked.

> **Reading an `empty` note:** the note carries the numbers that decide
> genuinely-nothing vs. broken — for `squarespace` that's `upcoming=0, past=N`
> (a working collection with nothing scheduled) versus `past=0` too (the
> collection is returning nothing at all). Don't "fix" a source that simply has
> no upcoming events. (Q-Center was flagged here as a chronic timeout through
> mid-2026; it was repaired and has been `ok` since — verified 2026-08-14.)

**Diagnostics — which sources parse vs. fail.** Every run prints a PER-SOURCE
REPORT and writes `data/refresh_report.json` classifying each source:
`ok` (returned events) · `empty` (an event scraper returned nothing — a fix target,
with a `note` saying why: "no Event JSON-LD", "0 VEVENTs", "upcoming=0", "page
layout may have changed", …) · `error` · `signal` (rss/reddit freshness-only) ·
`manual`. The refresh meta carries a `parser_problems` count.
```bash
make refresh-report # show the last run's per-source status, problems first
```
Reddit's anonymous `.rss` budget is ~1 request per ~30s window, so the fetcher is
rate-limit aware (reads `x-ratelimit-*`, skips calls that would 429) and refresh.py
**rotates** which subreddit gets the fresh fetch each run (persisted in
`data/.reddit_rotation.json`); the rest yield. Reddit never shows as an error.

**Front-end de-flooding.** The upcoming *list* collapses each repeating series
(recurring rules + repeated dated events) to its next occurrence with a cadence
badge; the calendar *grid* still shows every occurrence (`web/app.js`
`collapseSeries`). Recurring rules also project only **~2 months out**
(`RECUR_HORIZON`, clamped inside `expandOccurrences()`) — past that an endless weekly series
is noise; one-off dated events are unaffected. On narrow cells the grid renders
each event as a **thin category-colored bar** instead of a text chip (see the
Calendar view above) — never a count numeral, which is unreadable next to the
date. **Past is dimmed** (the calendar is for
what's ahead): a grid day before today gets a `.past` class (muted bg + faint
date, its chips at 0.5; `today`/`selected` override so the current day never
dims), and a list event whose start time has already passed (`eventPassed()` in
`app.js` — today's earlier events) gets `.event-row.past` at 0.5, lifting on
hover. (An empty-and-unclickable-past variant was tried 2026-07-24 and REVERTED
— Peter felt the faded past chips give the month charm; note they're recurring-
rule projections plus, since 2026-09-07, the last 7 days of one-off events carried
forward by `scrapers/retain.py`; older one-offs are still windowed today-onward.)

**Suggest a source (`web/`).** A native `<dialog>` form (`#suggest-dialog`) that
POSTs to a Google Form backend (field names → `entry.*` ids, no-cors POST, honeypot
field, then a thank-you) — reachable from the masthead CTA, the footer, and the
about dialog. No iframe, styled with the site's own elements.

**Subscribe feeds.** `refresh.py` writes two subscribable feeds of the published
events, alongside `communities.json`:
- `data/calendar.ics` — iCal (`pagegen/icsfeed.py`), for calendar apps.
- `data/calendar.rss` — RSS 2.0 (`pagegen/rssfeed.py`), one `<item>` per dated
  event (soonest first; recurring rules omitted). `serve.py` serves it as
  `application/rss+xml`.

Both are autodiscoverable via `<link rel="alternate">` in `index.html`. Public URLs:
`https://calendar.astoria.app/data/calendar.rss` (+ `.ics`); dev mirrors on
`calendar.ubbe.nyc`. There's no in-app "Subscribe" menu (removed earlier); the feeds
are fetchable directly. **serve.py change → `make svc-restart ENV=<env>`.**

**Schedule parsing (`normalize.parse_schedule`).** A no-LLM parser that turns a
free-text schedule line — "Every Sunday … | 10 – 11 am", "Trivia Tuesdays at 8pm" —
into `{time, recurring, date}`. Handles am/pm range inheritance ("11 – 1pm" → 11:00),
weekly ("every X" / plural "Xs") and monthly-nth ("first Wednesday") rules. Used by
the Socrates fetcher, whose list page has no start time: it fetches each event's
detail page (cheap cached HTML, no render) and reads the schedule line's time.
`tests/test_schedule.py` is the regression check.

**Missing-time enrichment (`scrapers/enrich.py`).** A post-scrape pass in
`refresh.py` (`enrich_times`) that recovers a start time for any dated event that
scraped without one: it fetches the event's own linked page (cached HTTP, no render)
and reads a start time — schema.org `Event.startDate` first (trusted), else a
conservative schedule-line scan of short leaf nodes (skips venue-hours boilerplate).
On listing/calendar URLs it trusts JSON-LD only (a stray time on a list page isn't
tied to *our* event — this guard killed a real false positive). The `rendered`
fetcher absolutizes its links so those detail pages are fetchable. Cut missing-time
events to ~1% (the rest are genuinely all-day or prose-only).

**Geocoding (for the Map view).** An event appears on the Map only if it has a
`location` string that geocodes to a precise point inside the Astoria bbox.
Currently **~99% of events are pinned.** Three pieces:

- **Assign a venue to feed-less events (`resolve_locations` in `refresh.py`).**
  Many scraped events carry no location (their feed omits it). Two curation layers
  in `sources.json` fill that in, applied just before geocoding:
  - a community's **`venue`** (a fixed address) → stamped onto any of its events
    that scraped WITHOUT a location. For single-venue sources (a museum, a bar, a
    run that always starts at the same spot). e.g. MoMI, Astoria Runners.
  - top-level **`location_overrides`** — `[{community, title_contains?,
    url_contains?, location}]` → sets a specific venue by matching an event, for
    sources whose events happen at DIFFERENT places (an off-site walking tour vs.
    an in-house exhibition) or a one-off. An override wins over the `venue` default.
- **Geocode (`scrapers/geocode.py`).** Turns a location into `{lat,lng}`: tries
  several query variants (address-only, name-only, drop parentheticals) + an
  Astoria-park/square anchor fallback, and rejects anything outside the bbox.
  Backend: **Google** (default here — `GEOCODER=google` + `GOOGLE_GEOCODING_KEY`
  in the gitignored `.geocode.env`; free Nominatim if absent). A **centroid guard**
  rejects Google's neighborhood/locality fallback (`types: neighborhood/locality`)
  so a name it can't place returns nothing rather than a wrong pin on the middle of
  Astoria.
- **When it runs.** The **6h refresh job geocodes new/un-cached locations itself**
  (`fill_geocache` — only cache-misses hit the network; a MISS is cached with a
  date and retried after 14 days, so it never re-hammers Google; writes the
  **tracked** `data/<env>/venues.json` via `ASTORIA_VENUES`, so pins persist across
  dist rebuilds). `refresh.py` then stamps each event from the cache (pure lookup).
  **The refresh commits that cache growth itself** (`commit_geocache`, scoped
  `git commit -- data/<env>/venues.json`, never a push; `ASTORIA_NO_AUTOCOMMIT=1`
  opts out; `make test-geocache`). It has to: the 05:00 dupes job aborts on a dirty
  tree, so an uncommitted new pin silently skipped that job's whole run (2026-08-09,
  2026-08-11). A path-scoped commit never sweeps in your own dirty or staged work.
  Manual: `make geocode ENV=<env>` (`FORCE=1` re-does the whole cache). The
  harder cases the automated pass can't place (a name with no address) are fixed by
  the LLM **`/curate` Phase 5** — it researches the venue and writes a `venue` /
  `location_override`. Coords promote with `promote-sources` (dev→prod).

**Recurring-rule drift check (`scripts/verify_rules.py`, no LLM).** The recurring
`manual_events` (bar trivia/bingo, group runs, food-pantry hours) are curated
because those venue sites publish no calendar and rarely state a time. This tool
re-checks them deterministically: for each rule it fetches the venue page and looks
for the activity (trivia/bingo/run/…) and the rule's weekday, classifying each as
`confirmed` (page corroborates activity + day), `review` (reachable but not
corroborated in static HTML — weekday drift, or JS-rendered; the detail names any
*other* weekday found near the activity), or `unreachable` (social-only / dead).
It never rewrites rules — it surfaces when a page stops matching what we publish.
```bash
make verify-rules   # writes data/rule_report.json (good for a weekly timer)
```

**Phase 2 — exploratory discovery (occasional, LLM).** `discover.py` asks the
local `claude` CLI (headless, web tools) for Astoria communities we DON'T already
track, auto-adds the new finds to the **source** `data/<env>/sources.json` as
`manual`+`"unverified"`, logs to `data/<env>/candidates.json`. The LLM is kept
out of the deterministic hot path entirely. Discovery is dev-only tooling (targets
`data/dev` via `ASTORIA_BASE`), then a deploy publishes:
```bash
make discover ENV=dev   # discover into data/dev, then deploy dev (build+refresh)
make discover-dry       # print finds, write nothing
```
**Scheduled discovery lives inside the nightly curate job (since 2026-11-30, Peter's
call: curate should both find and verify, every night; tune down later if usage needs
it).** Every night `src/curate_job.py` runs
`discover.py` against `data/dev` with `ASTORIA_NO_AUTOCOMMIT=1` before the agent starts,
prints a `DISCOVER:` line, and hands the agent the new finds to verify first (and to
delete any Astoria, Oregon hits).
**`discovery_denylist`** (top-level in sources.json, 2026-12-15): a deleted find leaves no
card, so name/url dedupe can't stop it coming back — AllEvents' Astoria page was deleted
three nights running and re-found a fourth. Entries are `{host, allow_paths?, reason,
denied_on}`; `discover.py` skips any find on that host or a subdomain (except paths under
`allow_paths` — allevents.in keeps `/org/` organizer pages) and lists them in the prompt.
The curate agent is told to add an entry when it deletes a find for its whole site.
refresh.py pops the key so it isn't served. Test `make test-discover`. `CURATE_DISCOVER=never` skips it; `DISCOVER_WEEKDAY`
in curate_job.py can restrict it to one weekday.
The finds then ride the same gate + promote + commit as the rest of the pass; a rollback
drops them. The old `astoria-calendar-dev-discover.{service,timer}` files are kept but
the timer is disabled.

### Scheduled (systemd timers)
`make install` (sudo) enables the two refresh timers, `make curate-install` / `make dupes-install` the LLM jobs; `make refresh-status` shows the schedule:
```
astoria-calendar-dev-refresh.timer    every 6h at :15   (dev  refresh)
astoria-calendar-prod-refresh.timer   every 6h at :15   (prod refresh)
astoria-calendar-curate.timer         daily  01:30       (nightly unattended curate, prod-on-green; runs discovery first)
astoria-calendar-dupes.timer          daily  05:00       (self-healing dupe job)
```
`make refresh-now ENV=dev|prod` fires one immediately; `make svc-logs ENV=…` follows.
Timers run as the installing user. Refresh needs only the venv; the LLM jobs also
need the `claude` CLI authenticated for that user.
`Persistent=true` catches up after downtime; a failed run leaves that env's
`communities.json` untouched. `TimeoutStartSec=600` on the refresh units (was 300,
which the parallelized-but-still-headless-heavy refresh was tripping). Services run
from `dist/<env>/`; no web restart needed for data (`serve.py` reads per request;
`/data/*` is `public, max-age=300, stale-while-revalidate=60, stale-if-error=3600`,
not `no-store` — see Caching in docs/architecture.md). Logs to `dist/<env>/data/regenerate.log`. **Editing a
refresh/discover unit:** `cp systemd/*.service /etc/systemd/system/ && sudo
systemctl daemon-reload` is enough — `make reinstall` also restarts the two public
web servers, which a timer-only change doesn't need.

### Self-healing dupe job (`make dupes-job`, daily)
`src/dupes_job.py` turns the interactive `calendar-dupe-check` skill into an unattended
daily job. It runs a **headless `claude` agent** (`claude -p`, a scoped allow-list of
Read/Edit/Bash tools behind `--permission-mode dontAsk` — see the flags note below)
that follows `.claude/skills/calendar-dupe-check/SKILL.md` on **dev only** — find
(dupe-scan + check-dupes), fix (rule-first / supersede fallback, keeping the OFFICIAL
source over the aggregator) — and leaves its fix uncommitted in dev. The agent never
touches prod or commits; the **runner** (not the agent) is what promotes: once dev's
fix gates green it runs `make promote-sources` + deploys prod itself, gates prod the
same way, and only then commits. Uncertain cases are deferred to
`data/dev/dupe_review_queue.json`. The runner is a **deterministic backstop** around the
agent: it snapshots git HEAD + the prod event count, and after the agent finishes it
independently re-runs the suite (`test-dedupe` + `test-dupescan`), re-audits prod
(`check-dupes ENV=prod`), and bounds the event-count drop (`MAX_EVENT_DROP=8`); if any
gate fails it `git reset --hard`s to the pre-run commit and redeploys both envs, so a bad
run self-reverts. **A big correct fix also reverts:** on 2026-12-28 the agent found and fixed
nine Q-Center/QNS duplicates, one over the limit, and the whole run was rolled back. If the
job rolls back, read `dupes_job.log` for the fix it lost before assuming it was a bad one. Because that recovery is a `git reset --hard`, the job **refuses to
start on a dirty tree** — it would eat your uncommitted work. That means anything
writing tracked files on a timer has to commit itself, or it silently costs a night's
run (see `commit_geocache` in the geocode section). **A stale `.git/index.lock`
self-heals:** a zero-byte one left on 2026-10-16 made every timer auto-commit fail for six
days as a bare log line, the tree stayed dirty, and the dupe job aborted daily. Every
auto-commit path (`commit_geocache`, `discover.commit_finds`, the dupe job's start and its
commits) now first calls `scrapers.util.heal_stale_index_lock`: a lock older than 10 min
(`STALE_LOCK_SECS`) with no git process whose cwd is in the repo (read from `/proc`) is
removed and logged as `STALE GIT LOCK REMOVED`; a fresh or in-use lock is left alone and
the commit fails and logs as before. Test `make test-git_lock`. The gate policy lives in
`src/dupes_gate.py` (pure, unit-tested via `make test-dupes`). `make dupes-job-dry` runs the finders only (no edits, no deploy).
Transcript → `dist/dev/data/dupes_job.log`; optional one-line status to uptime-kuma
(`src/notify.py`, `KUMA_PUSH_URL` in gitignored `.notify.env`). Timer +
`make dupes-install`. Design: `docs/archive/specs/2026-08-08-dupe-selfheal-job-design.md`.
Needs the `claude` CLI authenticated for the unit's user.

**⚠ THE TWO CLAUDE CALLS IN THIS REPO ARE NOT THE SAME KIND OF CALL, and only one
of them may be stripped (2026-09-21).** Both used to run a bare `claude -p` from
this working directory, which inherits the whole Claude Code harness — this
CLAUDE.md, any parent CLAUDE.md above it, the memory files, the skill
listing, hooks, MCP servers and every tool schema.

- **`dupes_scan.py` is text-in/JSON-out and takes the full strip** (`LEAN_ARGS` there;
  `--setting-sources ""` is the load-bearing flag, since the settings files are what
  pull in the CLAUDE.md/memory stack, not the system prompt). Measured on CLI
  2.1.274 over the nine real weekly chunks: the harness was a **flat ~57K tokens per
  call**, so the win is biggest on the small weeks — chunk 6 went 58,482 → 1,502
  tokens ($0.191 → $0.006), chunk 0 (42 KB of events) 77,951 → 20,971 ($0.299 →
  $0.111). Findings are unchanged: both paths return zero groups on the live
  calendar, and on a POSITIVE control built by re-injecting the dropped halves of
  five real merges from `dedupe_report.json` the lean path found all five groups on
  both of two runs — identical to the old path's better run, and one group MORE than
  its worse one.
- **`dupes_job.py`'s agent may NOT be stripped, and this was measured rather than
  assumed.** `--setting-sources ""` was checked directly and it removes
  `calendar-dupe-check` **and** `curate` from the agent's skill list — and AGENT_PROMPT's
  single instruction is to use that skill. `--tools ""` would take away the tools
  it needs. Its harness stays. What it DID get is the model pin it never had: it
  ran on the CLI's (Opus) default for months because nobody chose one. With
  these exact flags the agent boots on ~58K input tokens before doing anything,
  which cost **$0.499 on the default and $0.187 on `claude-sonnet-5`** — a ~62%
  cut on every turn of a run that can go 40 minutes, behind a gate that rolls
  the whole thing back if the suite or the audit fails.
  **Hardened further 2026-10-02:** the agent no longer gets a blanket
  `Bash Edit Read Write` grant. It now runs with `--permission-mode dontAsk`
  (denies anything not pre-approved; no `acceptEdits` blanket) plus a scoped
  `--allowedTools` — read-only `Read`/`Glob`/`Grep`, `Skill(calendar-dupe-check)`,
  `Edit` scoped to exactly `dupes_gate.AGENT_WRITABLE`'s four files, and `Bash`
  scoped to the specific `make deploy/dupe-scan/check-dupes/test-dedupe/
  test-dupescan` + `git status/diff` commands the skill's loop uses — plus
  `--strict-mcp-config` to drop MCP servers. The runner's file-scope gate
  (`dupes_gate.out_of_scope`) still re-checks the result independently and
  rolls back with a `scope` status if the agent strayed. See
  docs/deduplication.md.
- **⚠ `--bare` is not the flag for this**, in either file. It looks right and it
  forces `ANTHROPIC_API_KEY`/apiKeyHelper auth; the production CLI is on OAuth with no
  such key, so the job would stop authenticating at all.

### Nightly unattended curate (`make curate-job`, 01:30)
`src/curate_job.py` runs the curate skill unattended every night, built 2026-11-28 at
Peter's request ("your judgment is usually good enough... automatic promotion"). Same
shape as the dupe job and reusing `dupes_gate`'s helpers: a headless `claude -p` agent
(**Opus** — `claude-opus-5`; this pass is judgment and research, unlike the dupe job's
narrow Sonnet edit) works on DEV only and may edit only five data files
(`curate_job.AGENT_WRITABLE`: `data/dev/{sources,venues,venue_research,candidates,
dupe_review_queue}.json`), **never code**. A fix that needs code goes in its summary
under NEEDS A HUMAN (since 2026-11-30 only real asks go there; FYIs go under a separate
NOTES block, and the agent checks `git log` before re-flagging a code problem). The runner then gates: file scope, full `make test`, no new
check-dupes clusters, event drop <= 15 (`MAX_EVENT_DROP`), and **no source whose
`fetch` block the agent changed went from ok to not-ok** (`reconfigured` +
`broken_by_run`). Green → `promote-sources`, deploy prod, re-gate prod, commit with the
agent's summary block as the commit body. Red → `git reset --hard` + redeploy both.
- **Prompt rules learned from the first hand run (2026-11-28):** scope is Astoria / LIC /
  Sunnyside (11101-11106, 11109) only; never spoof a user agent or work around a bot
  wall; a hijacked domain (thespistheater.com became a slot-gambling site) is demoted to
  `manual` with a verified url, not "fixed"; dead domains are repointed only to a page it
  verified; it does not run discovery itself (the runner does, every night, and lists the
  finds in its prompt) and verifies `unverified` finds, tonight's first.
- **It rules on the dupe review queue.** The 05:00 Sonnet dupe job parks close calls as
  UNCERTAIN; the next night's curate (Opus) fetches both pages and decides, adding a
  `dupe_supersedes` if more likely than not the same happening (safe: the hidden copy
  resurfaces if the keeper disappears), and stamps `ruled_on`/`ruling` on the entry.
  `curate_brief.open_queue_entries` = upcoming, not "NOT a duplicate", not yet ruled.
  **Supersede selector trap:** `community` matches by `venue_key`, so a defer of
  `"Grove 34"` (meant for an aggregator's host-venue copy) also matches the venue's
  own `"Grove34"` source and hides its own page. When the defer target is an
  aggregator/IG copy, add a `source_url` substring (e.g. `events.qns.com`) to the
  defer. Caught 2026-12-01: grove34.com's 12/4 show was being dropped for OANA's copy.
  **`same_time: true`** on a rule (2026-12-28) pairs on date AND start minute, for one
  venue-wide rule with no title. Used for events.qns.com re-posting the whole Queens LGBT
  Center program as "NY LGBT Network Queens LGBT Center" with reworded titles. Don't fix
  that pair with a `venue_aliases` entry: the older title-scoped Q-Center rules match on
  `community` alone, so an alias makes the QNS copy match their `keep` and none of them fire.
- **The agent gets no arbitrary python.** `src/scripts/curate_brief.py` prints counts,
  problem sources, unpinned events and open queue entries; `src/scripts/render_probe.py`
  renders a JS page and tests selectors (added after the first unattended run couldn't
  repair Q-Center without it).
- **Why 01:30:** the host's hourly CPU for Nov 2026 has 01:00-04:00 at ~3% (00:00-00:20
  is busy with other builds + both refreshes; 05:00 the dupe job; 06:15 the refreshes). It must not
  overlap a refresh of the same dist; `TimeoutStartSec=3h` (agent 100 min) ends it by
  ~04:40. Overrunning into 05:05 just makes the dupe job abort on a dirty tree that night.
- First runs: by hand 25 min; unattended 24 min wall, 22 min CPU, promoted 5 files.
- Self-reports to uptime-kuma via `CURATE_KUMA_PUSH_URL` in gitignored
  `.notify-curate.env` (separate from the dupe job's so they don't overwrite each other).
  Transcript → `dist/dev/data/curate_job.log`; the summary is also the commit body, so
  `git log --grep "nightly curate"` is the readable history. Install: `make curate-install`.
  Tests: `make test-curate_job`. **Watch item:** soupsieve 4 (venv upgrade 2026-11-19)
  rejects a combinator chain inside `:has()` — `div:has(> div > .x)` errors; write
  `div:has(> .x) + div …` instead. It silently zeroed ZVC + Horror Club for 9 days.

### `/curate` — the tend-and-grow routine (project skill)
`.claude/skills/curate/SKILL.md` drives the whole maintenance pass by hand:
refresh → fix real parser breaks (not genuine empties) → investigate suspicious
count drops (rule out transient render flakiness first) → `verify-rules` for rule
drift → **audit** (`check-dupes` for residual duplicates + `check-links` to verify
each next-7-days event's link actually shows that event) → grow (discover new venues
AND re-probe known manual/freshness venues for a newly-published calendar) → final
clean refresh + scoped commits. Invoke it when health-checking or growing the source
set; it's the manual complement to the timers.

### Adding a new source (no LLM)
1. **Classify it:** `.venv/bin/python src/scripts/probe_venues.py --urls <events-url>`
   (or add it to `data/dev/venue_research.json` and probe that) → it reports the
   platform + calendar signals and recommends a fetcher.
2. **Add it to `data/dev/sources.json`** under the right category with a `fetch` block:
   - has a feed → `ical`/`rss`/`meetup`/`squarespace`/`aggregator`/`jsonld`;
     Eventbrite organizer page → `eventbrite` (auto-gated to Astoria/LIC/Sunnyside ZIPs);
   - JS calendar → `rendered` with CSS selectors (FullCalendar → `fullcalendar`);
     multi-location feed → add a `filter`; AJAX list → add `wait_for`/`min_count`;
   - no machine-readable events but stable weekly fixtures → `manual` + add
     `recurring` rows to `manual_events`.
3. `make deploy ENV=dev` and check `make refresh-report` — the source should show
   `ok` with an event count (or an `empty` note pointing at the selector to fix).
4. **Then re-run the dupe audit** (`make check-dupes ENV=dev` AND `make dupe-scan
   ENV=dev`). A new source that overlaps an existing one publishes visible
   duplicates immediately; adding four sources in 2026-08 surfaced three groups
   the deterministic passes couldn't catch. Don't consider a source landed until
   both scanners are clean.

> **A feed existing doesn't mean it's the right feed.** `theamericanoutlaws.com/
> events.ics` is a valid iCal — and it's the NATIONAL ticket-block calendar, so its
> `LOCATION` fields are Orlando FL, St. Louis MO and Glendale AZ. Wiring the
> obvious `.ics` would have injected out-of-state stadium events into an Astoria
> calendar; the chapter page (`/chapters/queens`, `rendered`) is the local source.
> **Always read a feed's actual LOCATION values before trusting it.**

> **When a website source supersedes an IG handle, remove the handle.** Scraping a
> venue's own site usually beats its Instagram (exact time, price, resolved venue,
> a canonical per-event URL), so keeping both just manufactures title-variant
> duplicates. Zero Vision Cinema and Astoria Horror Club were dropped from
> `ig-parser/handles.txt` the moment their site was wired — every one of their
> upcoming IG events was a duplicate. Same call as `qnscollaborative` before them.
> A *curator* repost (`@weheartastoria`) is different: it can't be removed the
> same way and `prefer_primary_over_curator` won't catch it either once the
> authoritative copy comes from a website source rather than an ig-parser primary,
> so those need a `dupe_supersedes`.
>
> **But check what each side actually carries before dropping one** — sometimes both
> earn their place. Astoria Music Collective keeps BOTH a `jsonld` feed and an IG
> handle because they cover different slices: the feed lists their forward DK PubLIC
> (LIC) bookings, while the IG carries the near-term Astoria residencies (open mics
> at The Local, Wild Goose and Shillelagh) that appear in no feed at all. They
> overlap on roughly one show, which is cheaper to supersede than to lose half the
> events. The test is coverage, not tidiness.

## Layout
Three trees (see Environments above): **`src/`** = shared source (code + the
unified frontend); **`data/{dev,prod}/`** = each instance's tracked file-DB;
**`dist/<env>/`** = the gitignored built+served runtime `make build ENV=<env>`
assembles and the services run from.

**`data/<env>/` — the per-env file-DB (tracked, nothing throwaway):**
- `sources.json` — registry / source of truth (curated + `fetch` config + `manual_events`)
- `venues.json` — location → {lat,lng} geocode cache (Map view)
- `candidates.json` — append-only log of discovery runs
- `venue_research.json` — venue scrapability backlog (statuses)

**`src/` — shared source (tracked):**
- `web/{index.html,style.css,app.js}` — the UNIFIED front-end (list + calendar + groups + map),
  one copy serving both envs; `web/vendor/leaflet/` — vendored Leaflet 1.9.4
- `serve.py` — static server (routes `/data/*` -> `./data`, else -> `./web`, relative to
  its dist); dependency-free (does NOT import `scrapers.paths`)
- `scrapers/paths.py` — `CODE_ROOT` (code) vs `BASE` (file-DB, `ASTORIA_BASE`) vs
  `DATA` (generated output, `ASTORIA_DATA`)
- `scrapers/` — fetchers + `normalize.py` (schema, date/time parsing, dedupe,
  flood-guard, category mapping):
  - feed-based: `reddit` `rss` `jsonld` `ical` `meetup` `squarespace` `aggregator`
    `nycparks` `spothopper`
  - HTML/headless: `framer` (Framer static HTML); `render.py` (Playwright → system
    Chromium: networkidle + scroll + retry + optional wait-for-selector); `socrates`
    (renders the list, then reads each event's detail page for the start time via
    `parse_schedule`), `fullcalendar`, and `rendered` — a generic parser configured
    by CSS selectors in the `fetch` block: `{item, title, date | date_attr(+date_epoch
    | +date_attr_sel), time, link, location, filter:{sel,contains}, wait_for, min_count}`
    - **`location`** — capture a per-card venue. Without it the event's location is
      the SOURCE NAME, which is right for a single-venue source and wrong for a
      roving series (Zero Vision Cinema screens at SingleCut, The Ditty and Medusa
      Art Studios); an uncaptured venue means the event can't pin on the map.
    - **`date_attr_sel`** — read `date_attr` off a DESCENDANT rather than the item
      itself, for semantic markup like `<local-time datetime="…">`. Prefer the
      attribute over the neighbouring text whenever both exist: the American
      Outlaws page renders "8:30 PM UTC", so parsing the display string publishes
      every event four hours wrong, while the ISO attribute is Eastern-converted
      correctly. When `date_attr` is set the time comes from that same ISO value.
  - `normalize.parse_schedule(text)` — no-LLM schedule-line → `{time, recurring, date}`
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
  - **Future events that leave the calendar are stubbed too** (`expire_withdrawn`,
    added 2026-09-24): a page whose event was merged away by dedupe, renamed or
    cancelled used to stay live, indexable and self-canonical until its date
    passed — 146 such orphans on prod, many near-duplicates of real pages. They
    become noindex "no longer on the calendar" stubs; an event that returns gets
    its live page back on the next run.
  - **`_write` skips identical bytes, so a page's mtime is its sitemap
    `<lastmod>`.** Every page used to be rewritten each 3h run with lastmod =
    today, which Google learns to ignore. `/` alone stays at the run date.
  - Every page carries the full card (`og:site_name`, `og:image` + 1200x630 +
    alt, all four `twitter:` tags). Event `<title>`s include the short date
    (`Trivia — Sep 24 at Venue, Astoria`) because a series publishes one page
    per occurrence and a third of them otherwise shared a title. Event JSON-LD
    carries Google's recommended fields (description, endDate from `end` with the
    same cross-midnight rule as app.js, image, eventAttendanceMode, geo); with no
    scraped location the address is an Astoria `PostalAddress`, never the venue
    name.
  - **`src/web/og.png` is generated by `src/scripts/build_og.py`** (headless
    Chromium, 1200x630). Re-run it if the site name or masthead art changes; the
    hand-made original was still lowercase and its blurb ran into the bridge.
    The homepage's canonical/og:url are hardcoded to prod on both envs (dev is
    `Disallow`'d and a copy of prod).
  - `tests/test_pages.py` is the regression check.
  - **`serve.py` routes `/e/ /venue/ /browse /this-weekend /today /sitemap.xml
    /robots.txt` → `pages/`; changing it needs `make svc-restart ENV=<env>`.**
- `refresh.py` — phase 1 (deterministic, no LLM), writes env `data/refresh_report.json`
- `discover.py` — phase 2 (LLM); `prompts/discover.md` — its (shared) prompt
- `scripts/probe_venues.py` — reusable classifier: given venue URLs, detects
  platform + machine-readable calendar signals and recommends a fetcher
- `scripts/verify_rules.py` — no-LLM drift check for curated recurring rules
  (`make verify-rules`); `tests/test_schedule.py` — `parse_schedule` regression test
- `scripts/check_dupes.py` — no-LLM audit flagging residual duplicate events the
  pipeline was too conservative to merge (`make check-dupes`, writes `dupe_check_report.json`)
- `scripts/check_links.py` — no-LLM audit fetching each next-7-days event's link to
  confirm the page shows that event (`make check-links`, writes `link_report.json`)
- `scrapers/geocode.py` + `scripts/geocode_venues.py` — geocode venues → `venues.json`
  (`make geocode`); refresh.py stamps events' lat/lng from it

**Other:**
- `dist/<env>/` — built runtime (copied code + `src/web` + sources/venues + generated
  `data/`); gitignored. Tooling's generated output (reports, `.bak`) routes here too
  via `ASTORIA_DATA`, so `data/` stays pristine.
- gitignored: `dist/` (all built data incl. `communities.json`, caches,
  `{refresh,rule,venue_probe}` reports, rotation, logs, `.bak`) + `.venv/`
- `.claude/skills/curate/SKILL.md` — the `/curate` tend-and-grow routine (runs on dev)
- `systemd/astoria-calendar-{dev,prod}.service` — the two web servers (:8780 / :8781),
  each running from `dist/<env>/`
- `systemd/astoria-calendar-{dev,prod}-refresh.{service,timer}` — per-env refresh (6h)
- `systemd/astoria-calendar-dev-discover.{service,timer}` — RETIRED 2026-11-30 (timer disabled; discovery runs inside curate every night). Kept for a by-hand run.
- `systemd/astoria-calendar-dupes.{service,timer}` — the daily self-healing dupe job
- `requirements.txt`, `requirements-dev.txt` (ruff, via `make setup-dev`), `Makefile`
  (`make test` runs every `tests/test_*.py`; `make test-<name>` runs one suite;
  `make lint` runs ruff), `LICENSE` (MIT)
