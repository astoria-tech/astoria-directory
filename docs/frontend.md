# Frontend

The site is a static single-page app in `src/web/`:

| File | Contents |
|---|---|
| `index.html` | Markup, metadata, dialogs, `?v=` cache tokens |
| `app.js` | All behavior: loading, filtering, the four views, recurring-rule expansion, the map, dialogs |
| `style.css` | The design system and responsive layout |
| `vendor/leaflet/` | Leaflet 1.9.4, self-hosted |
| `favicon.svg`, `favicon.dev.svg`, `og.png` | Icons and the link-preview card |

There is no build step and no framework. `app.js` fetches
`data/communities.json` once on load and renders everything from it. See
[architecture.md](architecture.md#the-served-artifact) for the data shape.

## Views

Four tabs in the toolbar. **List** is the default.

### List

Upcoming events grouped by day.

- Each repeating series (a recurring rule, or the same title at the same
  community on several dates) is collapsed to its next occurrence with a
  cadence badge.
- Today's finished events fold behind an "N earlier today" toggle, but only on
  the plain list. A search, a category filter or a picked day shows everything.
- An event in progress (a published `end` time, and now is between start and
  end) stays in its slot with a "Happening now" pill and an "ends …" line. An
  end time at or before the start time is read as the next day.
- Events whose start has passed are dimmed.
- Each row links to the event's own page. A geocoded event also gets a "see on
  map" button that switches to Map, flies to the venue and opens its popup.
- The category badge on each row is hidden below 700px.

### Calendar

A month grid. Every occurrence shows here, including each instance of a
recurring rule.

- Clicking a day switches to List filtered to that day. "Show all upcoming"
  clears it. Clicking an already selected day deselects it.
- Past days are dimmed.
- The grid is sized to fit the viewport below the sticky toolbar (minimum
  400px). `sizeCalendarGrid` writes the available height to `--cal-h`, and the
  six week rows split it.
- `syncCalendarDensity` measures a real chip to decide how many fit per cell,
  with a "+N more" line for the rest.
- **Compact mode.** `chipTextFits` places a probe chip with sample text ("8 PM
  Trivia") in a cell. If it does not fit, the grid gets `.compact` and each
  event renders as a thin bar in its category color, with no "+N more". The
  switch happens around a 90px cell, about 680px of viewport width.
- Sizing recomputes on resize, on switching to the tab, and when the filter row
  expands.

Recurring rules are expanded only about two months ahead (`RECUR_HORIZON`).

### Groups

Community cards grouped by category: platform, members or cadence, last
activity (linked to its source), tags, and upcoming events. There is no
freshness badge on the card; `last_activity.date` only colors the activity dot:

| Dot | Last activity |
|---|---|
| Green | In the future, or within 45 days |
| Amber | 46 to 120 days (or no date, low confidence) |
| Grey | Older, or no date |

### Map

Leaflet with Esri's keyless Light Gray Canvas tiles (a base layer plus a labels
overlay).

- One count pin per venue (events sharing coordinates). The popup lists that
  venue's events.
- Day chips: All upcoming (12 weeks), Today, Tomorrow, This week.
- Events without coordinates appear in an "Online & elsewhere" list beside the
  map.
- On load and when a day chip changes, the map fits the neighborhood bounds
  (`ASTORIA_BOUNDS` in `app.js`). Panning and zooming are free after that.
- The map initializes the first time the tab opens, because Leaflet needs a
  visible container to size itself.

## Routing

The active view is mirrored into `location.hash`: `#list`, `#calendar`,
`#groups`, `#map`. Views are linkable and survive a reload, and Back and Forward
move between tabs. An empty or unknown hash shows List.

- `setView(v)` switches views and writes the hash. The `hashchange` handler
  ignores the echo of its own write.
- A deep-linked view is applied at the end of `load()`, after the data is in.
- Switching to a different view scrolls to the top. Re-clicking the current tab
  does not.

## Filters and search

- **Category chips** sit below the toolbar. Each shows a count and the chips
  are sorted by it, largest first, with All pinned at the front. On Groups the
  counts are communities; on every other view they are events. Counts ignore
  the search box so the row does not reorder while typing.
- The chip row is one line high until the `+` toggle expands it. The toggle only
  appears when the chips overflow.
- **Search** filters across all views (90ms debounce). For events it matches
  title, community, category and location. For groups it matches name,
  description, platform and tags.
- The category filter and search apply to every view at once.

## Category colors

Each category has one color, used on every surface that represents it: the
filter chip (pale tint at rest, solid when active), the calendar chip or bar,
and the list badge. The filter row is therefore the legend for the calendar.

`CATEGORY_COLORS` in `app.js` is the only place these colors are defined. JS
writes `--cat` inline on each element and CSS reads `var(--cat, var(--sun))`.
Do not add a parallel copy in CSS.

Constraints when editing the palette:

- **Contrast.** Each color is a solid fill under white text on an active chip,
  so it must reach at least 4.5:1 against `#fff` (relative luminance 0.183 or
  lower).
- **Distinct hues.** Nine categories is near the limit for a qualitative
  palette. Neighboring categories must stay tellable apart.
- **The fallback.** Chips without a category (All, and the map's day chips) use
  `--sun` (`#e3a24c`). White on `--sun` is only 2.2:1, so active neutral chips
  use dark ink text. Check any shared chip rule against both.

Green is reserved for navigation: the active view tab, links, focus rings and
the "Happening now" state. No category uses it.

## Design system

| Token | Value | Use |
|---|---|---|
| `--paper` / `--paper-2` | `#ffffff` / `#f7f6f1` | Surfaces and page background |
| `--ink` | `#1b1d1a` | Body text |
| `--muted` / `--faint` | `#585c54` / `#8a8d83` | Secondary text. `--faint` is below 4.5:1 on white; keep it for non-essential text. |
| `--green` / `--green-deep` | `#15543b` / `#0f3d2b` | Primary: navigation and links |
| `--green-tint`, `--green-tint-2` | `#e7f0ea`, `#d7e7dd` | Tinted backgrounds |
| `--today`, `--today-tint` | `#b5882b`, `#fbf2da` | Today's cell |
| `--sun` | `#e3a24c` | Neutral chip color (from the masthead illustration) |
| `--border`, `--border-strong` | `#e6e4dd`, `#d4d1c6` | Rules and outlines |
| `--radius`, `--maxw` | `12px`, `1320px` | Corner radius and content width |

- **Type.** Source Serif 4 for headings and Inter for body, loaded from Google
  Fonts. Body size is fluid, `clamp(15px, 0.6vw + 13.6px, 16.5px)`.
- **Masthead.** An inline SVG illustration (sunrise, the Hell Gate Bridge,
  trees), the site title with a copy-link button, a "Last refreshed …" line
  (from `refresh.ran_at`) and the Suggest a source button.
- **Layout.** Fluid from 320px up. Breakpoints at 720, 700, 640, 500, 440 and
  390px handle the toolbar: the search moves to its own row at 640px and below,
  tabs tighten at 500px, and About moves to the end of the search row below
  390px. Test the whole width range, not just common device widths; the
  toolbar does not shrink, it clips.

## Dialogs

Both are native `<dialog>` elements, closed by the × button or a backdrop click.

- **About.** Opened by any element with `data-about-open` (the toolbar button
  and the footer link).
- **Suggest a source.** A form (name, link, kind, note, email) that posts to a
  Google Form's `formResponse` endpoint with `mode: "no-cors"`. Field names map
  to the form's `entry.*` ids in `app.js`. The response is opaque, so success is
  assumed. A hidden honeypot field silently discards bot submissions.

## Cache busting

`index.html` loads `style.css?v=<token>` and `app.js?v=<token>`. The server
marks versioned assets immutable for a year. **Any change to `style.css` or
`app.js` must bump the token**, or browsers and the CDN keep the old file. One
token covers both environments, since they share `src/web/`. The landing pages
read the token from `index.html`.

Leaflet is versioned by its own release number (`?v=1.9.4`).

## Per-environment differences

`make build` overlays `favicon.dev.svg` (violet) onto dev's `favicon.svg` so an
installed dev copy is easy to tell from prod. Nothing else in `src/web/`
differs between environments. The canonical URL and Open Graph URLs in
`index.html` point at prod in both; dev is not indexable.

## Accessibility

- View tabs use `role="tablist"`, `role="tab"` and `aria-selected`. The About
  button sits outside the tablist and has no tab role, because it opens a
  dialog rather than switching a view.
- The copy-link button announces "copied" through an `aria-live` region and
  falls back to `execCommand` where the Clipboard API is unavailable.
- Category chip colors meet 4.5:1 with white text. The About button text meets
  4.5:1 on white.
- Decorative SVGs carry `aria-hidden="true"`. Map day chips are a labeled
  `role="group"`.
- Touch targets in the toolbar are at least 40px tall.

## Checking changes

Screenshots show rendering but not behavior. For tab, scroll and layout
changes, drive real clicks with Playwright (installed in the venv, using the
system Chromium) and assert geometry across a sweep of widths from 320px up.
Remember that a short page clamps scroll positions, so "scrolled back to top"
can pass for the wrong reason.
