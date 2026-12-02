// ---- Astoria Community Calendar — list + calendar + map + groups ----
// Rendered from data/communities.json. The LIST is the default view: it's what
// most visitors come for, so the month grid lives on its own tab and hands off
// to the list. Events are one-off (date) or recurring (rule, expanded client-
// side). Data is rebuilt every 3h by refresh.py (see the repo's CLAUDE.md).

// ---- DOM refs ----
const $ = (id) => document.getElementById(id);
const CATEGORY_CHIPS = $("filters");
const CATEGORY_CHIPS_TOGGLE = $("filters-toggle");
const SEARCH_INPUT = $("search");
const LIST_VIEW = $("list-view");
const CAL_VIEW = $("calendar-view");
const GROUPS_VIEW = $("groups-view");
const CAL_GRID = $("cal-grid");
const CAL_TITLE = $("cal-title");
const EVENT_LIST = $("event-list");
const UPCOMING_TITLE = $("upcoming-title");
const CLEAR_DAY_BUTTON = $("clear-day");
const GROUPS_DIRECTORY = $("directory");
const GROUPS_COUNT = $("meta");
const FOOTER_UPDATED = $("generated");
const MAP_VIEW = $("map-view");
const ONLINE_LIST = $("online-list");
const MAP_COUNT = $("map-count");
const DAY_CHIPS = $("day-chips");   // the map's day filter (All/Today/Tomorrow/This week); clicked from 3 places below

// ---- constants ----
const VIEWS = ["list", "calendar", "groups", "map"];
// Astoria frame for the map: Queensboro Plaza (SW) up to the Con Ed Astoria plant (NE).
const ASTORIA_BOUNDS = [[40.744, -73.946], [40.789, -73.903]];

// The ONE category palette. Every colored surface derives from it by having JS
// write `--cat` inline (filter chips, calendar chips, row badges), so CSS never
// needs a second copy — style.css used to carry a parallel `--c-*` block that
// nothing read and that had already drifted out of sync.
//
// Two hard constraints on any edit here:
//  1. Each color is used as a SOLID fill under white text (an active filter chip),
//     so it must clear 4.5:1 against #fff — i.e. relative luminance <= 0.183.
//     Lowest headroom today is forums at 4.77:1; don't lighten anything casually.
//  2. Nine categories is at the practical limit for a qualitative palette, so the
//     hues are spread deliberately. forums/chat/media were ALL slate (#566a6f
//     twice, #5b6770 once) — invisible while color was decoration, but unusable
//     once the chip row became a color legend. They're now teal / rose / neutral.
const CATEGORY_COLORS = {
  meetups: "#3a6ea5",       // blue
  sports: "#2e7d5b",        // green
  parks: "#417a33",         // deeper green (was #4b8b3b — 4.15:1, under the bar)
  neighborhood: "#8a6228",  // bronze (was #9a6f2e — 4.48:1, under the bar)
  mutualaid: "#a14d4d",     // red
  arts: "#7a4f9e",          // purple
  forums: "#2f7d86",        // teal    (was slate)
  chat: "#a8547c",          // rose    (was the SAME slate as forums)
  media: "#5c6360",         // neutral gray — the press/meta category
};
const WEEKDAY_INDEX = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
const WEEKDAY_ABBR = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const MAP_PIN_ICON_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>`;
const PLATFORM_LABELS = { reddit: "Reddit", discord: "Discord", facebook: "Facebook", instagram: "Instagram", meetup: "Meetup", eventbrite: "Eventbrite", web: "Web" };
// Suggest-a-source posts to a Google Form backend (no iframe): our field names
// map to the form's hidden entry.* ids.
const GOOGLE_FORM_URL = "https://docs.google.com/forms/d/e/1FAIpQLSefq8FZWVYFYYcbzwjzLkQKs6YWe_-7hFvYPPTNh-9TPHpT7w/formResponse";
const GOOGLE_FORM_FIELDS = {
  name:  "entry.374692134",
  link:  "entry.2004632453",
  kind:  "entry.124315062",
  note:  "entry.1752461165",
  email: "entry.1406716912",
};

// Magic numbers, named once.
const MS_PER_DAY = 86400000;
const UPCOMING_WINDOW_DAYS = 84;   // the list + map's shared "upcoming" window (~12 weeks)
const POPUP_MAX_EVENTS = 12;       // cap on a map popup's event rows before "+N more"
const SEARCH_DEBOUNCE_MS = 90;
const COPY_FEEDBACK_MS = 1600;
// The month grid is capped to the screen (a full-height grid pushed the page past
// 1700px, so the last week sat below the fold). chipsPerCell/chipsPerCellWithMore
// below are MEASURED from the live layout rather than hardcoded, so they survive
// font/padding changes.
const CAL_GRID_MIN = 400;          // don't shrink the grid past this, even on a laptop
// The shortest chip still worth rendering as text. If this doesn't fit a cell, words
// aren't going to help anyone and we drop to bars.
const CHIP_PROBE_TEXT = "8 PM Trivia";
// Recurring rules (weekly trivia, jazz nights, etc.) project only this far out —
// past ~2 months an endless weekly series is noise, not a plan. One-off dated
// events are unaffected (they're already windowed by refresh.py). Clamped inside
// expandOccurrences(). startOfDay/addDays are function declarations (hoisted),
// so they're usable here even though they're defined further down, in Utilities.
const TODAY = startOfDay(new Date());
const RECUR_HORIZON = startOfDay(new Date(TODAY.getFullYear(), TODAY.getMonth() + 2, TODAY.getDate()));

// ---- state ----
let siteData = null;
let activeCategory = "all";            // category filter (shared)
let currentView = "list";              // one of VIEWS; mirrored into location.hash
let selectedDay = null;                // 'YYYY-MM-DD' or null
let showEarlierToday = false;          // today's already-finished events, folded by default
let calendarYear = TODAY.getFullYear();
let calendarMonth = TODAY.getMonth();  // 0-indexed
let chipsPerCell = 4;                  // chips that fit when the day DOESN'T overflow
let chipsPerCellWithMore = 3;          // chips that fit alongside a "+N more" line
let compactCells = false;              // cell too narrow for words -> one bar per event
let mapDayFilter = "all";              // 'all' | 'today' | 'tomorrow' | 'week'
let leafletMap = null;
let markerLayer = null;
const venueMarkers = new Map();        // "lat,lng" -> Leaflet marker, for "see on map" jumps
let searchDebounceTimer;
let copyFeedbackTimer;

// ---- utilities ----
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}
const escapeAttr = escapeHtml;

// Untrusted scraped data must never produce a javascript:/data: URL that could run
// in the visitor's browser — that would be stored XSS served from our own domain.
// Mirrors the intent of `_safe_href` in src/pagegen/render.py, but is intentionally
// stricter about relative URLs: a single-slash site-relative path ("/venue/x") is
// allowed; a protocol-relative "//host/..." or a "/\host" (a browser treats both as
// an absolute URL to another host) is not. Anything else, including an empty/missing
// url, falls back to "#".
function safeHref(url) {
  url = (url || "").trim();
  if (!url) return "#";
  if (url === "/" || /^\/[^/\\]/.test(url)) return url;
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(url);
  if (scheme && ["http", "https", "mailto"].includes(scheme[1].toLowerCase())) return url;
  return "#";
}
function categoryColor(id) { return CATEGORY_COLORS[id] || "var(--green)"; }
function eventHref(ev) { return safeHref(ev.url || ev.source_url || ""); }
function compareOccurrences(a, b) {
  return a.date.localeCompare(b.date) || (a.time || "99").localeCompare(b.time || "99");
}

// ---- date/time utils (wall-clock, noon to dodge TZ edges) ----
function toDateKey(d) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
function parseDateKey(s) { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d, 12); }
function addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
function startOfDay(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate(), 12); }

function formatTime(t) {
  if (!t) return "";
  const [h, m] = t.split(":").map(Number);
  const ap = h >= 12 ? "PM" : "AM";
  const h12 = ((h + 11) % 12) + 1;
  return m ? `${h12}:${String(m).padStart(2, "0")} ${ap}` : `${h12} ${ap}`;
}

// nth-weekday-of-month, e.g. "3rd Tuesday". nth = -1 means the LAST such weekday
// in the month — the form a "last Thursday" schedule rule emits. Positive nth
// behavior is unchanged from before this was added.
function nthWeekdayOfMonth(y, m, dow, nth) {
  if (nth < 0) {
    for (let day = 31; day >= 1; day--) {
      const dt = new Date(y, m, day, 12);
      if (dt.getMonth() !== m) continue;
      if (dt.getDay() === dow) return dt;
    }
    return null;
  }
  let count = 0;
  for (let day = 1; day <= 31; day++) {
    const dt = new Date(y, m, day, 12);
    if (dt.getMonth() !== m) break;
    if (dt.getDay() === dow) { count++; if (count === nth) return dt; }
  }
  return null;
}

// Format a refresh stamp for the "Last refreshed …" label. Accepts a date-only
// "2026-08-12" or a naive local date+time "2026-08-12T15:42:07" (refresh.ran_at).
// Date-only is parsed from components to avoid the UTC-midnight day-shift.
function formatRefreshStamp(v) {
  const hasTime = /T\d/.test(v);
  let dt;
  if (hasTime) {
    dt = new Date(v);                       // naive local time — no tz shift
  } else {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v);
    if (!m) return v;
    dt = new Date(+m[1], +m[2] - 1, +m[3]); // local midnight, not UTC
  }
  if (isNaN(dt)) return v;
  return hasTime
    ? dt.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    : dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

// ---- event model: recurrence, filtering, collapsing, ongoing/passed ----

// Expand one event into concrete dated instances within [start,end].
function expandOccurrences(ev, start, end) {
  const out = [];
  if (ev.recurring) {
    const windowEnd = end < RECUR_HORIZON ? end : RECUR_HORIZON;  // recurring caps at ~2 months out
    const rule = ev.recurring, dow = WEEKDAY_INDEX[rule.byday];
    if (rule.freq === "weekly" && dow != null) {
      for (let d = new Date(start); d <= windowEnd; d = addDays(d, 1))
        if (d.getDay() === dow) out.push({ ...ev, date: toDateKey(d) });
    } else if (rule.freq === "monthly" && dow != null) {
      let y = start.getFullYear(), m = start.getMonth();
      while (new Date(y, m, 1) <= windowEnd) {
        const d = nthWeekdayOfMonth(y, m, dow, rule.nth || 1);
        if (d && d >= start && d <= windowEnd) out.push({ ...ev, date: toDateKey(d) });
        if (++m > 11) { m = 0; y++; }
      }
    }
  } else if (ev.date) {
    const d = parseDateKey(ev.date);
    if (d >= start && d <= end) out.push({ ...ev });
  }
  return out;
}

function eventMatchesFilters(ev) {
  if (activeCategory !== "all" && ev.category !== activeCategory) return false;
  const q = SEARCH_INPUT.value.trim().toLowerCase();
  if (!q) return true;
  return [ev.title, ev.community, ev.category, ev.location]
    .filter(Boolean).join(" ").toLowerCase().includes(q);
}

// All matching instances in [start,end], sorted by date then time.
function matchingOccurrences(start, end) {
  if (!siteData) return [];
  const all = [];
  for (const ev of siteData.events || []) {
    if (!eventMatchesFilters(ev)) continue;
    for (const inst of expandOccurrences(ev, start, end)) all.push(inst);
  }
  all.sort(compareOccurrences);
  return all;
}

// Collapse repeating series to their next occurrence. Input is sorted soonest-
// first, so the first instance of each series is kept; we tag it with a cadence
// ("weekly"/"biweekly"/"monthly") inferred from the gap to the next occurrence.
function collapseSeries(list) {
  const key = (ev) => ev.recurring
    ? `r|${(ev.community || "").toLowerCase()}|${ev.title.toLowerCase()}|${ev.recurring.byday}`
    : `d|${(ev.community || "").toLowerCase()}|${ev.title.toLowerCase().replace(/\s+/g, " ").trim()}`;
  const kept = new Map();   // key -> first instance (a copy we may tag)
  const out = [];
  for (const ev of list) {
    const k = key(ev);
    if (!kept.has(k)) {
      const copy = { ...ev };
      kept.set(k, copy);
      out.push(copy);
    } else {
      const first = kept.get(k);
      if (!first._cadence) {
        if (first.recurring) {
          first._cadence = first.recurring.freq === "monthly" ? "monthly" : "weekly";
        } else {
          const gap = Math.round((parseDateKey(ev.date) - parseDateKey(first.date)) / MS_PER_DAY);
          first._cadence = gap <= 9 ? "weekly" : gap <= 16 ? "biweekly"
            : gap <= 45 ? "monthly" : "regularly";
        }
      }
    }
  }
  return out;
}

// An event happening RIGHT NOW: it's today, its start is behind us, a source gave
// us an end time, and we're still before that end. Only a few structured sources
// (iCal DTEND, JSON-LD endDate) publish an end, so most events never qualify — they
// fall through to the plain start-time test in eventPassed. Cross-midnight guard: an
// end clock at/behind the start (starts 10 PM, ends 1 AM) is treated as tomorrow.
function eventOngoing(ev) {
  if (!ev.date || !ev.time || !ev.end) return false;
  const d = parseDateKey(ev.date);
  if (toDateKey(d) !== toDateKey(TODAY)) return false;
  const now = new Date();
  const [sh, sm] = ev.time.split(":").map(Number);
  const [eh, em] = ev.end.split(":").map(Number);
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate(), sh, sm);
  let finish = new Date(now.getFullYear(), now.getMonth(), now.getDate(), eh, em);
  if (finish <= start) finish = addDays(finish, 1);
  return start < now && now < finish;
}

// An event whose start time is already behind us. The upcoming data is today-onward,
// so in practice this only grays TODAY's earlier events (a 10am talk viewed at 5pm) —
// days before today never appear in the list. Timeless/all-day events on today aren't
// treated as passed (we don't know when they start). An event still in progress
// (eventOngoing) is NOT passed — it stays live in its time slot rather than folding
// into "N earlier today".
function eventPassed(ev) {
  if (!ev.date) return false;
  const d = parseDateKey(ev.date);
  if (toDateKey(d) !== toDateKey(TODAY)) return d < TODAY;
  if (!ev.time) return false;
  if (eventOngoing(ev)) return false;
  const now = new Date();
  const [h, m] = ev.time.split(":").map(Number);
  return new Date(now.getFullYear(), now.getMonth(), now.getDate(), h, m) < now;
}

// ---- category filters ----

// Which kind of thing the chips are filtering right now. Groups browses
// communities; every other view browses events.
const filterKind = (v) => (v === "groups" ? "groups" : "events");

// How much each category holds, for the view you're looking at. Drives both the
// chip's number and the chip ORDER. Deliberately not reactive to the search box:
// the number exists to justify the order ("this one has the most"), so it's a
// whole-category total, and live facet counts would reflow the entire row on
// every keystroke.
function categoryCounts(kind) {
  if (!siteData) return {};
  const counts = {};
  for (const c of siteData.categories) counts[c.id] = 0;
  if (kind === "groups") {
    for (const c of siteData.categories) counts[c.id] = (c.communities || []).length;
  } else {
    for (const ev of siteData.events || []) if (ev.category in counts) counts[ev.category] += 1;
  }
  return counts;
}

function buildFilters() {
  if (!siteData) return;
  // Order by how much is behind each chip. The categories ship in a hand-written
  // order that put Forums & Boards and Chat & Hangouts first — the two with zero
  // events — so the first two things anyone clicked on the list came back empty.
  const kind = filterKind(currentView);
  const counts = categoryCounts(kind);
  const total = kind === "groups"
    ? Object.values(counts).reduce((a, b) => a + b, 0)
    : (siteData.events || []).length;
  const ordered = siteData.categories.slice().sort(
    (a, b) => (counts[b.id] - counts[a.id]) || a.name.localeCompare(b.name));
  const chip = (id, name, color, count) =>
    `<button class="chip${activeCategory === id ? " active" : ""}" data-cat="${escapeAttr(id)}"`
    + (color ? ` style="--cat:${color}"` : "")
    + `>${escapeHtml(name)}<span class="chip-count">${count}</span></button>`;
  const chips = [chip("all", "All", null, total)]
    .concat(ordered.map((c) => chip(c.id, c.name, categoryColor(c.id), counts[c.id])));
  CATEGORY_CHIPS.innerHTML = chips.join("");
  CATEGORY_CHIPS.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCategory = btn.dataset.cat;
      CATEGORY_CHIPS.querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
      renderAll();
    });
  });
  syncFilterToggle();
}

// The category chips clamp to one row; show the +/– toggle only when they
// overflow it, and expand on click.
function syncFilterToggle() {
  if (CATEGORY_CHIPS.classList.contains("expanded")) { CATEGORY_CHIPS_TOGGLE.hidden = false; return; }
  CATEGORY_CHIPS_TOGGLE.hidden = CATEGORY_CHIPS.scrollHeight <= CATEGORY_CHIPS.clientHeight + 2;
}
CATEGORY_CHIPS_TOGGLE.addEventListener("click", () => {
  const expanded = CATEGORY_CHIPS.classList.toggle("expanded");
  CATEGORY_CHIPS_TOGGLE.setAttribute("aria-expanded", String(expanded));
  CATEGORY_CHIPS_TOGGLE.textContent = expanded ? "–" : "+";
  syncCalendarDensity();   // the filter bar just changed height; the grid's cap follows it
});
window.addEventListener("resize", () => {
  if (!CATEGORY_CHIPS.classList.contains("expanded")) syncFilterToggle();
  syncCalendarDensity();
});

// ---- list view ----

function renderUpcoming() {
  let list, heading;
  if (selectedDay) {
    const d = parseDateKey(selectedDay);
    list = matchingOccurrences(d, d);
    heading = `Events on ${WEEKDAY_ABBR[d.getDay()]}, ${MONTH_ABBR[d.getMonth()]} ${d.getDate()}`;
    CLEAR_DAY_BUTTON.hidden = false;
  } else {
    // Collapse each repeating series (a recurring rule, or the same event listed
    // on many dates) down to its NEXT occurrence so a weekly class doesn't flood
    // the browse list. The calendar grid still shows every occurrence. BUT once the
    // user has narrowed with a search, the list is already short and scoped, so we
    // show every occurrence individually (matching the group card's behavior).
    const raw = matchingOccurrences(TODAY, addDays(TODAY, UPCOMING_WINDOW_DAYS));
    list = SEARCH_INPUT.value.trim() ? raw : collapseSeries(raw);
    heading = "Upcoming events";
    CLEAR_DAY_BUTTON.hidden = true;
  }
  UPCOMING_TITLE.textContent = heading;

  if (!list.length) {
    EVENT_LIST.innerHTML = `<p class="empty">No events match. Try another category or clear the search.</p>`;
    return;
  }

  // Group by date into real per-day buckets, each closed before the next opens.
  // These used to stay open, so every day nested inside the previous one (37
  // deep), which made "today's rows" inexpressible in the DOM.
  const days = [];
  for (const ev of list) {
    if (!days.length || days[days.length - 1].date !== ev.date) days.push({ date: ev.date, events: [] });
    days[days.length - 1].events.push(ev);
  }

  // Fold away what's already finished TODAY, so the list opens on the next thing
  // happening rather than on this morning's leftovers. Only on the plain browse
  // list: once you've searched, filtered or picked a day you're hunting something
  // specific, and hiding a match you asked for would be wrong.
  const browsing = !selectedDay && !SEARCH_INPUT.value.trim() && activeCategory === "all";
  const todayKey = toDateKey(TODAY);

  let html = "";
  for (const day of days) {
    const d = parseDateKey(day.date);
    const rel = relativeDayLabel(d);
    html += `<div class="day-group"><p class="day-label">${MONTH_ABBR[d.getMonth()]} ${d.getDate()} <span class="dow">· ${WEEKDAY_ABBR[d.getDay()]}${rel ? " · " + rel : ""}</span></p>`;
    const foldable = browsing && day.date === todayKey;
    const earlier = foldable ? day.events.filter(eventPassed) : [];
    const rest = foldable ? day.events.filter((ev) => !eventPassed(ev)) : day.events;
    if (earlier.length) {
      html += `<button type="button" class="show-earlier" aria-expanded="${showEarlierToday}">`
        + (showEarlierToday ? "Hide earlier" : `${earlier.length} earlier today`)
        + `</button>`;
      if (showEarlierToday) html += earlier.map((ev) => eventRow(ev)).join("");
    }
    html += rest.map((ev) => eventRow(ev)).join("");
    html += `</div>`;
  }
  EVENT_LIST.innerHTML = html;
}

function relativeDayLabel(d) {
  const diff = Math.round((startOfDay(d) - TODAY) / MS_PER_DAY);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  if (diff > 1 && diff < 7) return "This week";
  return "";
}

function eventRow(ev, withDate) {
  const ongoing = eventOngoing(ev);
  const past = eventPassed(ev) ? " past" : "";
  const now = ongoing ? " now" : "";
  const cadence = ev._cadence || (ev.recurring ? (ev.recurring.freq === "monthly" ? "monthly" : "weekly") : "");
  const recur = cadence ? `<span class="recur-badge">· ${cadence}</span>` : "";
  const loc = ev.location ? ` <span class="loc">· ${escapeHtml(ev.location)}</span>` : "";
  const href = eventHref(ev);
  // Day-grouped lists (upcoming) show time only; flat lists (map bubbles, online)
  // add the day + date since their rows span different days. An event in progress
  // keeps its START time as the column anchor (the list sorts by start, so hiding it
  // scrambled the visible order) and stacks a small "ends 5 PM" line under it; the
  // "Happening now" badge rides the title instead.
  let when;
  if (ongoing) {
    const endLine = ev.end
      ? `<span class="ends"><span class="ends-lbl">ends</span> <span class="ends-tm">${formatTime(ev.end)}</span></span>`
      : "";
    when = `<span class="tm">${formatTime(ev.time)}</span>${endLine}`;
  } else if (withDate) {
    const d = ev.date ? parseDateKey(ev.date) : null;
    const day = d ? `<span class="wd">${WEEKDAY_ABBR[d.getDay()]}, ${MONTH_ABBR[d.getMonth()]} ${d.getDate()}</span>` : "";
    const tm = ev.time ? `<span class="tm">${formatTime(ev.time)}</span>` : "";
    when = day + tm || "—";
  } else {
    when = ev.time ? formatTime(ev.time) : "—";
  }
  // A "see on map" jump, only in the upcoming list (withDate falsy) and only when the
  // event actually has a venue pin — map popups/online rows never get it.
  const pinned = typeof ev.lat === "number" && typeof ev.lng === "number";
  const mapBtn = (!withDate && pinned)
    ? `<button class="map-jump" data-lat="${ev.lat}" data-lng="${ev.lng}" title="See on map"
        aria-label="See ${escapeAttr(ev.title)} on the map">${MAP_PIN_ICON_SVG}</button>`
    : "";
  const liveBadge = ongoing ? `<span class="now-badge">Happening now</span> ` : "";
  return `<div class="event-row${past}${now}">
    <a class="event-open" href="${escapeAttr(href)}" target="_blank" rel="noopener noreferrer">
      <span class="when">${when}</span>
      <span class="body">
        <span class="t">${liveBadge}${escapeHtml(ev.title)}${recur}</span>
        <span class="sub">${escapeHtml(ev.community || "")}${loc}</span>
      </span>
      <span class="cat-tag" style="--cat:${categoryColor(ev.category)}">${escapeHtml(ev.category || "")}</span>
    </a>${mapBtn}
  </div>`;
}

// ---- calendar view ----

// Can a day cell fit legible chip TEXT? Measured with a real .ev probe (so chip
// padding/border/font all count) against the cell's content box — never a breakpoint,
// since the answer depends on font and padding as much as viewport width. Compact is
// lifted for the measurement, because compact styling hides the very text we're sizing.
function chipTextFits() {
  const cell = CAL_GRID.querySelector(".cal-cell");
  if (!cell) return !compactCells;
  const wasCompact = CAL_GRID.classList.contains("compact");
  CAL_GRID.classList.remove("compact");
  const probe = document.createElement("div");
  probe.className = "ev";
  probe.textContent = CHIP_PROBE_TEXT;
  probe.style.cssText = "position:absolute;visibility:hidden;white-space:nowrap;width:auto";
  cell.appendChild(probe);
  const cellStyle = getComputedStyle(cell);
  const room = cell.clientWidth - parseFloat(cellStyle.paddingLeft || 0) - parseFloat(cellStyle.paddingRight || 0);
  const fits = probe.offsetWidth <= room;
  probe.remove();
  CAL_GRID.classList.toggle("compact", wasCompact);
  return fits;
}

// Cap the grid at whatever height is left under the sticky toolbar + filter bar.
function sizeCalendarGrid() {
  const toolbar = document.querySelector(".toolbar");
  const filters = document.querySelector(".filters");
  const head = document.querySelector(".cal-head");
  if (!toolbar || !filters || !head) return;
  const headStyle = getComputedStyle(head);
  const used = toolbar.offsetHeight + filters.offsetHeight
    + head.offsetHeight + parseFloat(headStyle.marginBottom || 0)
    + parseFloat(getComputedStyle(document.querySelector("main.wrap")).paddingTop || 0)
    + 18;                         // a little breathing room below the grid
  const avail = Math.max(window.innerHeight - used, CAL_GRID_MIN);
  CAL_GRID.style.setProperty("--cal-h", `${Math.round(avail)}px`);
}

// With the row height now fixed, work out how many chips actually fit in a cell and
// re-render if that changed. Converges in one pass: cell height no longer depends on
// its own content, so the recomputed count is stable.
function syncCalendarDensity() {
  if (CAL_VIEW.hidden) return;
  sizeCalendarGrid();
  const cell = CAL_GRID.querySelector(".cal-cell");
  if (!cell) return;
  // Words or bars? Decide first — the density measurement below reads the resulting
  // element height, and a bar is far shorter than a chip.
  const compact = !chipTextFits();
  CAL_GRID.classList.toggle("compact", compact);
  const probe = CAL_GRID.querySelector(".ev");
  if (!probe) {                       // nothing on screen (filtered to empty) — mode only
    if (compact !== compactCells) { compactCells = compact; renderCalendar(); }
    return;
  }
  const cellStyle = getComputedStyle(cell);
  const gap = parseFloat(cellStyle.rowGap || 4);
  const date = cell.querySelector(".cal-date");
  const free = cell.clientHeight
    - parseFloat(cellStyle.paddingTop || 0) - parseFloat(cellStyle.paddingBottom || 0)
    - (date ? date.offsetHeight + gap : 0);
  const slot = probe.offsetHeight + gap;
  // The "+N more" line is much shorter than a chip, so budget its real height rather
  // than giving up a whole chip slot to it — that's a free extra event per cell.
  const moreEl = CAL_GRID.querySelector(".cal-more");
  const moreH = (moreEl ? moreEl.offsetHeight : 15) + gap;
  const fit = Math.max(1, Math.floor(free / slot));
  const fitMore = Math.max(1, Math.floor((free - moreH) / slot));
  if (compact !== compactCells || fit !== chipsPerCell || fitMore !== chipsPerCellWithMore) {
    compactCells = compact; chipsPerCell = fit; chipsPerCellWithMore = fitMore;
    renderCalendar();
  }
}

function renderCalendar() {
  CAL_TITLE.textContent = `${MONTH_NAMES[calendarMonth]} ${calendarYear}`;
  const first = new Date(calendarYear, calendarMonth, 1, 12);
  const gridStart = addDays(first, -first.getDay());           // back to Sunday
  const last = new Date(calendarYear, calendarMonth + 1, 0, 12);
  const gridEnd = addDays(last, 6 - last.getDay());            // forward to Saturday

  // bucket matching instances by date
  const buckets = {};
  for (const inst of matchingOccurrences(gridStart, gridEnd)) (buckets[inst.date] ||= []).push(inst);

  let html = WEEKDAY_ABBR.map((d) => `<div class="cal-dow">${d}</div>`).join("");
  for (let d = new Date(gridStart); d <= gridEnd; d = addDays(d, 1)) {
    const key = toDateKey(d);
    const dayEvents = buckets[key] || [];
    const other = d.getMonth() !== calendarMonth ? " other" : "";
    const isToday = key === toDateKey(TODAY) ? " today" : "";
    const past = d < TODAY ? " past" : "";        // days behind us — the calendar is for what's ahead
    const has = dayEvents.length ? " has" : "";
    const selected = key === selectedDay ? " selected" : "";
    // How many chips fit is a function of the row height, which is a function of the
    // viewport (see sizeCalendarGrid). Overflowing days give up one chip slot to the
    // "+N more" line so nothing is clipped mid-chip. Compact cells spend every slot on
    // a bar instead — there's no "+N more" line to make room for, since a numeral
    // there would be mistaken for the date, which is the whole point of compact mode.
    const shown = dayEvents.length > chipsPerCell ? (compactCells ? chipsPerCell : chipsPerCellWithMore) : dayEvents.length;
    const chips = dayEvents.slice(0, shown).map((ev) =>
      `<div class="ev" style="--cat:${categoryColor(ev.category)}"><span class="ev-t">${ev.time ? formatTime(ev.time) + " " : ""}</span>${escapeHtml(ev.title)}</div>`
    ).join("");
    const more = (!compactCells && dayEvents.length > shown) ? `<div class="cal-more">+${dayEvents.length - shown} more</div>` : "";
    html += `<div class="cal-cell${other}${isToday}${past}${has}${selected}" data-date="${key}">
      <span class="cal-date">${d.getDate()}</span>${chips}${more}</div>`;
  }
  CAL_GRID.innerHTML = html;

  CAL_GRID.querySelectorAll(".cal-cell.has").forEach((cell) => {
    cell.addEventListener("click", () => {
      selectedDay = selectedDay === cell.dataset.date ? null : cell.dataset.date;
      renderCalendar(); renderUpcoming();
      // Picking a day hands off to the List tab (which now lives elsewhere),
      // filtered to it — "Show all upcoming" there clears the filter. Clicking an
      // already-selected day just deselects, so it stays put on the grid.
      if (selectedDay) setView("list");
    });
  });
}

// ---- groups view ----

function communityMatchesSearch(c) {
  const q = SEARCH_INPUT.value.trim().toLowerCase();
  if (!q) return true;
  return [c.name, c.description, c.platform, ...(c.tags || [])].join(" ").toLowerCase().includes(q);
}

function communityFreshness(la) {
  if (!la || !la.date) return la && la.confidence === "low"
    ? { label: "Quiet", cls: "fresh-quiet", rel: "" }
    : { label: "Unverified", cls: "fresh-unknown", rel: "" };
  const days = Math.round((Date.now() - new Date(la.date + "T12:00:00").getTime()) / MS_PER_DAY);
  const rel = (n) => n < 0 ? (Math.abs(n) < 30 ? `in ${Math.abs(n)}d` : `in ${Math.round(Math.abs(n) / 30)}mo`)
    : n === 0 ? "today" : n < 7 ? `${n}d ago` : n < 60 ? `${Math.round(n / 7)}w ago` : `${Math.round(n / 30)}mo ago`;
  if (days < 0) return { label: "Upcoming", cls: "fresh-active", rel: rel(days) };
  if (days <= 14) return { label: "Active", cls: "fresh-active", rel: rel(days) };
  if (days <= 45) return { label: "Recent", cls: "fresh-recent", rel: rel(days) };
  if (days <= 120) return { label: "Quiet", cls: "fresh-quiet", rel: rel(days) };
  return { label: "Dormant", cls: "fresh-dormant", rel: rel(days) };
}

function renderGroups() {
  if (!siteData) return;
  const cats = siteData.categories
    .filter((cat) => activeCategory === "all" || cat.id === activeCategory)
    .map((cat) => ({ ...cat, communities: cat.communities.filter(communityMatchesSearch) }))
    .filter((cat) => cat.communities.length);

  const shown = cats.reduce((n, c) => n + c.communities.length, 0);
  const all = siteData.categories.reduce((n, c) => n + c.communities.length, 0);
  GROUPS_COUNT.textContent = `${shown} of ${all} groups`;

  GROUPS_DIRECTORY.innerHTML = cats.length
    ? cats.map(renderGroupCategory).join("")
    : `<p class="empty">No groups match.</p>`;
}

function renderGroupCategory(cat) {
  return `<section class="category">
    <div class="category-head"><h2>${escapeHtml(cat.name)}</h2><span class="count">${cat.communities.length}</span></div>
    ${cat.blurb ? `<p class="category-blurb">${escapeHtml(cat.blurb)}</p>` : ""}
    <div class="cards">${cat.communities.map(renderGroupCard).join("")}</div>
  </section>`;
}

// Upcoming events for one group, matched by community name. Unlike the calendar's
// "Upcoming" list (which collapses each series to its next occurrence), a group's
// own card lists EVERY occurrence individually — recurring rules expanded and
// repeated dated events kept — out to 3 months, so a weekly fixture shows all its
// upcoming dates rather than a single collapsed row.
function communityOccurrences(name) {
  if (!siteData) return [];
  const start = TODAY;
  const end = startOfDay(new Date(TODAY.getFullYear(), TODAY.getMonth() + 3, TODAY.getDate()));
  const all = [];
  for (const ev of siteData.events || []) {
    if ((ev.community || "") !== name) continue;
    for (const inst of expandOccurrences(ev, start, end)) all.push(inst);
  }
  all.sort(compareOccurrences);
  return all;
}

function groupCardEventRow(ev) {
  const d = parseDateKey(ev.date);
  const when = `${WEEKDAY_ABBR[d.getDay()]}, ${MONTH_ABBR[d.getMonth()]} ${d.getDate()}${ev.time ? " · " + formatTime(ev.time) : ""}`;
  return `<a class="card-event" href="${escapeAttr(eventHref(ev))}" target="_blank" rel="noopener noreferrer">
    <span class="ce-when">${when}</span>
    <span class="ce-title">${escapeHtml(ev.title)}</span>
  </a>`;
}

function renderGroupCard(community) {
  const fresh = communityFreshness(community.last_activity);
  const lastActivity = community.last_activity || {};
  const activity = lastActivity.summary
    ? `<div class="activity"><span class="dot ${fresh.cls}"></span><span>${escapeHtml(lastActivity.summary)}${lastActivity.source_url ? ` <a class="src" href="${escapeAttr(safeHref(lastActivity.source_url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(lastActivity.where || "source")} ↗</a>` : ""}</span></div>`
    : "";
  const pills = [];
  if (community.members) pills.push(`<span class="pill">${escapeHtml(community.members)}</span>`);
  if (community.cadence) pills.push(`<span class="pill">${escapeHtml(community.cadence)}</span>`);
  const metaRow = pills.length ? `<div class="meta-row">${pills.join("")}</div>` : "";
  const tags = (community.tags || []).map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("");
  const discovery = community.discovery || {};
  const found = discovery.found_via ? `<div class="found">found via ${escapeHtml(discovery.found_via)}${discovery.found_on ? ` · ${escapeHtml(discovery.found_on)}` : ""}</div>` : "";
  const evs = communityOccurrences(community.name);
  const events = evs.length ? `<button class="card-events-toggle" aria-expanded="false">${evs.length} upcoming event${evs.length !== 1 ? "s" : ""} <span class="caret">▾</span></button>
    <div class="card-events" hidden>${evs.map(groupCardEventRow).join("")}</div>` : "";
  return `<article class="card">
    <div class="card-top"><span class="badge">${PLATFORM_LABELS[community.platform] || "Web"}</span></div>
    <h3><a href="${escapeAttr(safeHref(community.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(community.name)} <span class="arrow">↗</span></a></h3>
    <p>${escapeHtml(community.description || "")}</p>
    ${activity}${metaRow}
    ${tags ? `<div class="tags">${tags}</div>` : ""}
    ${found}${events}
  </article>`;
}

// Expand/collapse a group card's upcoming-events list (delegated, cards re-render).
GROUPS_DIRECTORY.addEventListener("click", (evt) => {
  const btn = evt.target.closest(".card-events-toggle");
  if (!btn) return;
  const list = btn.nextElementSibling;
  const open = list.hidden;
  list.hidden = !open;
  btn.classList.toggle("open", open);
  btn.setAttribute("aria-expanded", String(open));
});

// ---- map view ----

function mapDateRange() {
  if (mapDayFilter === "today") return [TODAY, TODAY];
  if (mapDayFilter === "tomorrow") return [addDays(TODAY, 1), addDays(TODAY, 1)];
  if (mapDayFilter === "week") return [TODAY, addDays(TODAY, 6)];
  return [TODAY, addDays(TODAY, UPCOMING_WINDOW_DAYS)];   // all upcoming
}

function initMap() {
  // Free panning/zoom (no maxBounds) — recenter is explicit (page load + day chips).
  leafletMap = L.map("map", { zoomControl: true, scrollWheelZoom: true });
  // Basemap: Esri "Light Gray Canvas" — a keyless light-gray Positron equivalent.
  // CARTO's basemaps.cartocdn.com/light_all Positron tiles started gating that CDN
  // behind an API key (tiles came back stamped "API KEY REQUIRED"); Esri's public
  // gray canvas keeps the same clean aesthetic with no account/key. Two layers = the
  // Positron look: a label-free base plus a thin labels/reference overlay (matching
  // what light_all baked into one tile). maxNativeZoom 16 is the base's deepest LOD;
  // maxZoom 18 lets Leaflet upscale those tiles so pins stay zoomable past the native
  // ceiling instead of 404-ing.
  const esri = (svc) => `https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/${svc}/MapServer/tile/{z}/{y}/{x}`;
  L.tileLayer(esri("World_Light_Gray_Base"), {
    attribution: 'Tiles &copy; <a href="https://www.esri.com/">Esri</a> &mdash; Esri, HERE, Garmin, &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    minZoom: 10, maxNativeZoom: 16, maxZoom: 18,
  }).addTo(leafletMap);
  L.tileLayer(esri("World_Light_Gray_Reference"), {
    minZoom: 10, maxNativeZoom: 16, maxZoom: 18, pane: "overlayPane",
  }).addTo(leafletMap);
  markerLayer = L.layerGroup().addTo(leafletMap);
}

function venuePinIcon(count) {
  return L.divIcon({ className: "venue-pin", html: `<span>${count}</span>`,
                     iconSize: [28, 28], iconAnchor: [14, 14], popupAnchor: [0, -14] });
}

function renderMap(recenter) {
  if (MAP_VIEW.hidden) return;            // only when the Map tab is visible
  const firstInit = !leafletMap;
  if (firstInit) initMap();
  const [start, end] = mapDateRange();
  // Collapse repeating series to their next occurrence (a weekly trivia shows one
  // pin-event, not 12) — same treatment as the upcoming list.
  const list = collapseSeries(matchingOccurrences(start, end));
  const byVenue = new Map(), online = [];
  for (const ev of list) {
    if (typeof ev.lat === "number" && typeof ev.lng === "number") {
      const k = `${ev.lat},${ev.lng}`;
      if (!byVenue.has(k)) byVenue.set(k, { lat: ev.lat, lng: ev.lng, name: ev.location, events: [] });
      byVenue.get(k).events.push(ev);
    } else {
      online.push(ev);
    }
  }
  markerLayer.clearLayers();
  venueMarkers.clear();
  for (const [venueKey, venue] of byVenue) {
    const rows = venue.events.slice(0, POPUP_MAX_EVENTS).map((ev) => eventRow(ev, true)).join("");
    const more = venue.events.length > POPUP_MAX_EVENTS ? `<p class="popup-more">+${venue.events.length - POPUP_MAX_EVENTS} more</p>` : "";
    const marker = L.marker([venue.lat, venue.lng], { icon: venuePinIcon(venue.events.length) })
      .bindPopup(`<div class="map-popup"><h3>${escapeHtml(venue.name || "")}</h3>${rows}${more}</div>`,
                 { maxWidth: 340 })
      .addTo(markerLayer);
    venueMarkers.set(venueKey, marker);
  }
  ONLINE_LIST.innerHTML = online.length ? online.map((ev) => eventRow(ev, true)).join("")
    : `<p class="empty">Everything for this selection is on the map.</p>`;
  const eventCount = list.length, placeCount = byVenue.size;
  MAP_COUNT.textContent = `${eventCount} event${eventCount !== 1 ? "s" : ""} · ${placeCount} place${placeCount !== 1 ? "s" : ""}`
    + (online.length ? ` · ${online.length} online/elsewhere` : "");
  leafletMap.invalidateSize();            // it was display:none when first created
  // Recenter to the Astoria frame ONLY on first load or a day-filter change —
  // category/search changes and tab re-opens keep the user's current pan/zoom.
  if (firstInit || recenter) leafletMap.fitBounds(ASTORIA_BOUNDS);
}

DAY_CHIPS.addEventListener("click", (evt) => {
  const btn = evt.target.closest(".chip");
  if (!btn) return;
  mapDayFilter = btn.dataset.day;
  DAY_CHIPS.querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
  renderMap(true);   // day change recenters to the Astoria frame
});

function centerMapInView() {
  // Centers against the usable area under the sticky toolbar + filter bar, not the
  // whole viewport: a naive scrollIntoView({block:"center"}) tucks the map's top
  // under that sticky chrome on a short screen.
  const el = $("map");
  if (!el) return;
  const chrome = (document.querySelector(".toolbar")?.offsetHeight || 0)
    + (document.querySelector(".filters")?.offsetHeight || 0);
  const rect = el.getBoundingClientRect();
  const avail = window.innerHeight - chrome;
  const slack = Math.max(0, (avail - rect.height) / 2);
  const top = window.scrollY + rect.top - chrome - slack;
  window.scrollTo({ top: Math.max(0, top) });
}

// "See on map" — switch to the Map tab, then fly to this event's venue pin and open
// its popup. If the map's day filter is hiding the pin, drop back to "All" first so
// it shows. setView's plain scroll-to-top is wrong for this entry point (you want to
// land looking AT the map, not the masthead with the map somewhere below), so
// centerMapInView replaces it here.
function jumpToMap(lat, lng) {
  const key = `${lat},${lng}`;
  setView("map");                          // makes the map visible + renders it
  if (!venueMarkers.has(key)) {            // pin filtered out by the day chip -> reset to All
    mapDayFilter = "all";
    DAY_CHIPS.querySelectorAll(".chip")
      .forEach((b) => b.classList.toggle("active", b.dataset.day === "all"));
    renderMap();
  }
  // Same tick as setView's scroll-to-top, so only this final position ever paints.
  centerMapInView();
  const marker = venueMarkers.get(key);
  const target = [parseFloat(lat), parseFloat(lng)];
  // Attach BEFORE flyTo, and keep a fallback. Two ways the popup was being missed:
  // Leaflet can skip the animation and fire `moveend` synchronously inside flyTo —
  // which used to happen before the listener was attached on the following line —
  // and if the map is already at the target it never fires `moveend` at all.
  if (marker) {
    leafletMap.once("moveend", () => marker.openPopup());
    setTimeout(() => { if (!marker.isPopupOpen()) marker.openPopup(); }, 800);
  }
  leafletMap.flyTo(target, Math.max(leafletMap.getZoom(), 16), { duration: 0.6 });
}

// The four renders every cross-view change (category, search) needs to re-run.
function renderAll() { renderCalendar(); renderUpcoming(); renderGroups(); renderMap(); }

EVENT_LIST.addEventListener("click", (evt) => {
  const mapBtn = evt.target.closest(".map-jump");
  if (mapBtn) { evt.preventDefault(); jumpToMap(mapBtn.dataset.lat, mapBtn.dataset.lng); return; }
  if (evt.target.closest(".show-earlier")) { showEarlierToday = !showEarlierToday; renderUpcoming(); }
});

// ---- view + controls (setView) ----

// The active tab is mirrored into location.hash so a view is linkable and
// survives a refresh. `fromHash` suppresses the write-back when we're REACTING
// to a hash change (a click writes the hash; hashchange must not rewrite it).
function setView(v, fromHash) {
  if (!VIEWS.includes(v)) v = "list";      // unknown/empty hash -> the default view
  const changed = currentView !== v;
  // Groups counts communities, everything else counts events — so crossing that
  // line re-tallies and re-orders the chips.
  const kindChanged = filterKind(v) !== filterKind(currentView);
  currentView = v;
  if (kindChanged && siteData) buildFilters();
  LIST_VIEW.hidden = v !== "list";
  CAL_VIEW.hidden = v !== "calendar";
  MAP_VIEW.hidden = v !== "map";
  GROUPS_VIEW.hidden = v !== "groups";
  for (const t of VIEWS) {
    const btn = $("tab-" + t);
    btn.classList.toggle("active", v === t);
    btn.setAttribute("aria-selected", v === t);
  }
  if (!fromHash && location.hash.slice(1) !== v) location.hash = v;
  if (v === "map") renderMap();           // lazy-init + draw on first open
  if (v === "calendar") syncCalendarDensity();   // needs to be visible to measure
  // A tab switch swaps the whole content area, so land at the top of the new view
  // rather than wherever the old one happened to be scrolled to. Without this,
  // clicking a day far down the calendar grid — or a "see on map" pin low in the
  // list — drops you into the middle of the destination. Only on a real change,
  // so the first paint keeps whatever scroll the browser restored.
  if (changed) window.scrollTo({ top: 0 });
}
for (const t of VIEWS) $("tab-" + t).addEventListener("click", () => setView(t));
// Back/forward between tabs, and pasted #map links. Ignore the echo of our OWN
// write: setView sets location.hash, which fires hashchange a tick later, which
// used to re-enter setView and call renderMap() a second time — tearing down the
// markers and with them the popup a "see on map" jump had just opened.
window.addEventListener("hashchange", () => {
  const v = location.hash.slice(1) || "list";
  if (v === currentView) return;                  // already showing it; nothing to do
  setView(v, true);
});
$("cal-prev").addEventListener("click", () => { if (--calendarMonth < 0) { calendarMonth = 11; calendarYear--; } renderCalendar(); });
$("cal-next").addEventListener("click", () => { if (++calendarMonth > 11) { calendarMonth = 0; calendarYear++; } renderCalendar(); });
$("cal-today").addEventListener("click", () => { calendarYear = TODAY.getFullYear(); calendarMonth = TODAY.getMonth(); selectedDay = null; renderCalendar(); renderUpcoming(); });
CLEAR_DAY_BUTTON.addEventListener("click", () => { selectedDay = null; renderCalendar(); renderUpcoming(); });

// ---- masthead: copy link / about dialog / suggest form ----

// Copy a link to the CURRENT VIEW — location.href carries the tab in its hash, so
// this shares "the map" rather than just the homepage.
(function () {
  const btn = $("copy-link"), status = $("copy-status");
  if (!btn) return;
  async function copy(text) {
    // navigator.clipboard needs a secure context (https or localhost). Fall back
    // rather than failing silently if this is ever served over plain http.
    if (navigator.clipboard?.writeText) {
      try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* fall through */ }
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:absolute;left:-9999px;top:0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    ta.remove();
    return ok;
  }
  // Beside the title, vertically centred on it — but only where it actually
  // fits. Try that first, then measure: if the mark lands on the title text or
  // runs off-screen, drop it below instead. CSS can't ask this question, and the
  // answer isn't a clean breakpoint — the title wraps to two lines on small
  // phones (leaving room beside line one) and snaps to a single column-filling
  // line around 414-430px, where there's none.
  function placeCopyLink() {
    const h1 = document.querySelector(".masthead h1");
    if (!h1 || !h1.firstChild) return;
    const clears = () => {
      const c = btn.getBoundingClientRect();       // re-read: the class just moved it
      const range = document.createRange();
      range.selectNodeContents(h1.firstChild);
      const onText = [...range.getClientRects()].some((x) =>
        c.left < x.right - 1 && c.right > x.left + 1 && c.top < x.bottom - 1 && c.bottom > x.top + 1);
      return !onText && c.right <= window.innerWidth - 2 && c.left >= 2;
    };
    btn.classList.remove("inside", "below");        // 1. beside, outside the h1 box
    if (clears()) return;
    btn.classList.add("inside");                    // 2. beside, inside the box
    if (clears()) return;
    btn.classList.remove("inside");                 // 3. give up and drop below
    btn.classList.add("below");
  }
  placeCopyLink();
  window.addEventListener("resize", placeCopyLink);
  // Fonts land after first paint and change where the title wraps.
  if (document.fonts?.ready) document.fonts.ready.then(placeCopyLink);

  btn.addEventListener("click", async () => {
    const ok = await copy(location.href);
    btn.classList.toggle("copied", ok);
    if (status) status.textContent = ok ? "Link copied" : "Couldn't copy — press Ctrl+C";
    clearTimeout(copyFeedbackTimer);
    copyFeedbackTimer = setTimeout(() => {
      btn.classList.remove("copied");
      if (status) status.textContent = "";
    }, COPY_FEEDBACK_MS);
  });
})();

// About dialog (native <dialog>): opened from any [data-about-open] trigger --
// the toolbar button beside the view tabs and the footer link both qualify --
// and closed on × or backdrop.
(function () {
  const dlg = $("about-dialog"), close = $("about-close");
  const triggers = document.querySelectorAll("[data-about-open]");
  if (!dlg || !triggers.length) return;
  triggers.forEach((t) => t.addEventListener("click", () => dlg.showModal()));
  if (close) close.addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", (evt) => { if (evt.target === dlg) dlg.close(); });
})();

// Suggest-a-source: a native form that POSTs to a Google Form backend (no iframe).
// Map our field names -> the form's hidden entry.* ids, fire a no-cors POST, then
// swap to a thank-you. A honeypot field silently drops bots.
(function () {
  const dlg = $("suggest-dialog");
  if (!dlg) return;
  const form = $("suggest-form"), body = $("suggest-body"), thanks = $("suggest-thanks");
  const submit = $("suggest-submit"), errBox = $("suggest-error");

  function reset() {
    form.reset();
    errBox.hidden = true;
    body.hidden = false;
    thanks.hidden = true;
    submit.disabled = false;
    submit.textContent = "Send it →";
  }
  function openDialog() { reset(); dlg.showModal(); }

  $("suggest-header").addEventListener("click", openDialog);
  $("suggest-link").addEventListener("click", openDialog);
  $("about-suggest").addEventListener("click", () => { $("about-dialog").close(); openDialog(); });
  $("suggest-close").addEventListener("click", () => dlg.close());
  $("suggest-cancel").addEventListener("click", () => dlg.close());
  $("suggest-done").addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", (evt) => { if (evt.target === dlg) dlg.close(); });

  form.addEventListener("submit", async (evt) => {
    evt.preventDefault();
    const data = new FormData(form);

    // Honeypot filled => almost certainly a bot. Pretend success, send nothing.
    if ((data.get("_gotcha") || "").trim()) { body.hidden = true; thanks.hidden = false; return; }

    const name = (data.get("name") || "").trim();
    const link = (data.get("link") || "").trim();
    if (!name || !link) {
      errBox.textContent = "Please add at least a name and a link.";
      errBox.hidden = false;
      return;
    }
    errBox.hidden = true;

    const params = new URLSearchParams();
    for (const [key, entry] of Object.entries(GOOGLE_FORM_FIELDS)) {
      const v = (data.get(key) || "").trim();
      if (v) params.append(entry, v);
    }

    submit.disabled = true;
    submit.textContent = "Sending…";
    try {
      // no-cors: the response is opaque (Google doesn't send CORS headers), but the
      // POST still lands. We can't read status, so success is optimistic.
      await fetch(GOOGLE_FORM_URL, {
        method: "POST",
        mode: "no-cors",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: params.toString(),
      });
      body.hidden = true;
      thanks.hidden = false;
    } catch (_) {
      submit.disabled = false;
      submit.textContent = "Send it →";
      errBox.textContent = "Hm, that didn't go through — check your connection and try again.";
      errBox.hidden = false;
    }
  });
})();

// ---- event wiring ----

SEARCH_INPUT.addEventListener("input", () => {
  clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(renderAll, SEARCH_DEBOUNCE_MS);
});

// ---- load ----

async function load() {
  try {
    const res = await fetch("data/communities.json");   // edge-cached ~5 min (see serve.py)
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    siteData = await res.json();
  } catch (err) {
    // textContent, not innerHTML: err.message is ultimately network/response-
    // derived and must never be interpreted as markup.
    const p = document.createElement("p");
    p.className = "empty";
    p.textContent = `Couldn't load the data (${err.message}).`;
    LIST_VIEW.replaceChildren(p);
    return;
  }
  if (siteData.generated_at) FOOTER_UPDATED.textContent = `updated ${siteData.generated_at}`;
  // Surface freshness under the masthead title. Prefer refresh.ran_at (date+time,
  // reads as genuinely fresh since we refresh every few hours); fall back to the
  // date-only generated_at.
  const stamp = siteData.refresh?.ran_at || siteData.generated_at;
  const lastRefreshedLabel = $("cal-updated");
  if (stamp && lastRefreshedLabel) lastRefreshedLabel.textContent = `Last refreshed ${formatRefreshStamp(stamp)}`;
  buildFilters();
  renderCalendar();
  renderUpcoming();
  renderGroups();
  // Apply any deep-linked tab LAST, so a #map landing has data to draw (Leaflet
  // also needs its container un-hidden before it can size itself).
  setView(location.hash.slice(1) || "list", true);
}

load();
