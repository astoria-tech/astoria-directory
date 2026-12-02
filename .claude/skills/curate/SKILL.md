---
name: curate
description: End-to-end tend-and-grow pass for the Astoria directory — deploy the data, fix any broken parsers, investigate suspicious drops in event counts, verify recurring-rule drift, then do an exploratory pass for new venues AND new event pages/calendars on venues we already track. Use when the user wants to "curate", "tend the directory", "run the refresh and check everything", "find new venues", or otherwise health-check + grow the source set. Scoped to ~/projects/personal/astoria-directory.
---

# curate

The Astoria directory is only as good as its sources. This routine keeps the
existing ones healthy and grows the set — first the **deterministic health pass**
(no LLM), then the **exploratory growth pass** (LLM discovery). Work through the
phases in order; each builds on the last. Everything runs from the project root
(`~/projects/personal/astoria-directory`) via its `.venv` and `make` targets.

**Curate on `dev`.** You edit the **dev source data** (`data/dev/sources.json`) and
the shared frontend (`src/web/`, now one copy serving both envs) and apply it with
**`make deploy ENV=dev`** (= build `dist/dev/`
+ refresh). `make` defaults to `ENV=dev`. Diagnostics/data live in the built
`dist/dev/`. Prod is only touched by explicit promotion in Phase 5 once dev looks
good — never fix straight into prod.

Announce what you're doing per phase, and **commit** logically-scoped changes as
you go (match the repo's commit voice; end with the standard Co-Authored-By line).
Only `src/` + `data/` are tracked (generated `dist/` is not), so never commit data.
Never push. If you change sources/fetchers, `make deploy ENV=dev` before committing.

## Phase 1 — Deploy & fix parsers (deterministic)

1. **Baseline the counts first** (so drops are detectable). Snapshot per-community
   event counts from the currently-deployed dev artifact BEFORE re-deploying:
   ```bash
   .venv/bin/python -c "import json,collections; d=json.load(open('dist/dev/data/communities.json')); \
   c=collections.Counter(e['community'] for e in d['events']); \
   print(json.dumps(dict(c), indent=0))"
   ```
2. **Deploy dev:** `make deploy ENV=dev` (build + refresh; ~1 min, several headless renders).
3. **Read the diagnostics:** `make refresh-report` (reads `dist/dev/`). It groups
   sources as `ok / empty / error / signal / manual` with a `note` on each problem.
4. **Fix real parser breaks.** For every `empty`/`error` source, decide *broken vs.
   genuinely-nothing* — don't "fix" a source that simply has no upcoming events:
   - Read the `note`. `upcoming=0, past=N` or "no upcoming events" on a working
     feed = genuine; leave it.
   - "no JSON-LD / 0 items / layout may have changed" = likely broken. Probe it:
     `.venv/bin/python src/scripts/probe_venues.py --urls <events-url>` and/or render it
     (`from scrapers.headless import render_html`) to inspect the live DOM.
   - Fix by adjusting the `fetch` block in `data/dev/sources.json` (new selectors, a
     `wait_for`/`min_count` for AJAX lists, or a better fetcher type) — config, not
     code, wherever possible. `make deploy ENV=dev` and confirm the source goes `ok`.

## Phase 2 — Investigate suspicious drops

5. **Diff against the baseline** from step 1. Flag any source whose count fell
   sharply — especially a healthy source that dropped to **0** (the classic case:
   an AJAX calendar captured before it populated, like QED's FullCalendar).
   - **Rule out transient render flakiness first:** re-deploy (`make deploy ENV=dev`)
     or render the one URL standalone a couple times. If it recovers, it was timing —
     harden it with a `wait_for` on the real content selector rather than chasing ghosts.
   - If it's a **systematic** change (site moved, feed retired, selector rot, rate
     limit), fix the fetcher or reclassify the source, and note what changed.
   - A drop that's genuinely fewer upcoming events (season ended) is fine — say so.

## Phase 3 — Verify recurring-rule drift

6. `make verify-rules` — re-checks curated recurring rules (in `data/dev`) against
   venue pages.
   - `confirmed` — page still corroborates the activity + weekday. Good.
   - `review` — if the detail names a *different* weekday near the activity, the
     venue likely moved the night: update that rule's `byday` in `manual_events`.
     If it's "not found in static HTML (may be JS-rendered)", optionally render the
     page to confirm before touching anything.
   - `unreachable` — dead/social-only; leave it, or drop if the venue is truly gone.

## Phase 4 — Audit: duplicates & upcoming-week links (deterministic, then verify)

Two cheap audits that catch what the pipeline can't see on its own — a duplicate it
was too conservative to merge, and an event that parses fine but links nowhere useful
(the DiWine/Quays failure mode). Both read the deployed dist, so run them after
Phase 1's clean deploy.

7. **Residual duplicates:** `make check-dupes ENV=dev`. The refresh pipeline already
   dedupes hard, but only *within a venue* — this flags same-date events it left
   separate that look like the same show (a distinctive title double-listed by two
   sources, an aggregator copy under a different venue name). Each is a JUDGEMENT
   call, not an auto-fix: if two really are the same event, fix the source that
   mis-attributes it (a `location_override`, a title/venue normalization, or drop the
   redundant source); if they're genuinely distinct (two bars' own trivia nights),
   leave them — the check errs toward surfacing. `no suspected residual duplicates ✓`
   means nothing to do. (Writes `dupe_check_report.json`.)

   Then run the **LLM dupe pass**: invoke the `calendar-dupe-check` skill. It
   finds duplicates the deterministic passes missed and closes the loop
   (improve the rule, or add a `dupe_supersedes` fallback), pushing only
   test-guarded, confident fixes. **Drain the review queue:** read
   `data/dev/dupe_review_queue.json` and present each deferred group as a human
   judgement call — promote to prod (via `make promote-sources` + `make deploy
   ENV=prod`), adjust, or dismiss (removing it from the queue).

8. **Upcoming-week links:** `make check-links ENV=dev`. For every event in the next 7
   days it fetches the `url` and checks the page actually shows that event, bucketing
   each: `ok` (title on the page) · `bare-domain` (links to a site root — the DiWine
   home-page smell) · `dead` (404 / DNS / malformed URL) · `blocked` (403/429 —
   anti-bot or rate-limit; a real page that declined the bot) · `social`
   (Instagram/Facebook, login-walled) · `unconfirmed` (reachable but JS-rendered, so
   the title isn't in static HTML). It prints a **deduped** hand-verify list of the
   `dead` / `bare-domain` / `unconfirmed` links. **Open each flagged link yourself
   (WebFetch or render) and confirm it shows the right event on the right date**, then
   fix the source: repoint a home-page/wrong link at the real event page, drop a
   truly-dead one, or wire a proper per-event fetcher. A `dead` link — especially a
   malformed URL — is a real bug; fix it. `blocked`/`social` are informational
   (spot-check one or two in a browser, don't chase them). Re-run after fixes.
   (Writes `link_report.json`.)

## Phase 5 — Grow: new venues AND new calendars on known venues (exploratory, LLM)

9. **New venues.** Run discovery dry first, review, then apply the good finds:
   ```bash
   make discover-dry            # prints finds, writes nothing (targets data/dev)
   ```
   Discovery adds finds to `data/dev/sources.json` as `manual`+`unverified`. Don't
   stop there — for each find with a real site, **probe it and wire a proper fetcher**
   (`probe_venues.py`) rather than leaving it manual, then `make deploy ENV=dev` and
   verify it publishes. (`make discover ENV=dev` runs discovery + deploy in one.)
10. **New event pages on venues we already track.** The higher-yield, often-missed
   pass: a venue we carry as `manual` or freshness-only may have *since* published a
   scrapable calendar. Work the backlog in `data/dev/venue_research.json` (statuses
   like `squarespace-content`, `wix-js`, `booking-platform`, `recurring-rule`) plus
   any `manual` sources and Phase-3 `review` venues:
   - Re-probe their sites for a newly-added calendar/feed:
     `.venv/bin/python src/scripts/probe_venues.py <urls-or-json>` (looks for iCal / RSS /
     `?format=json` / tribe / JSON-LD / FullCalendar signals).
   - Also check for a dedicated `/events`, `/calendar`, or `/whats-on` path that
     didn't exist before, and for an Eventbrite/Dice organizer page.
   - When one now has machine-readable events, upgrade its `fetch` block from
     `manual` → the right fetcher (see CLAUDE.md "Adding a new source"), deploy, and
     confirm it goes `ok`. This is exactly how Bookshop (jsonld→rendered) and the
     Board Game Club (manual→meetup) were recovered.

## Phase 6 — Pin the map: fix locations, then geocode (LLM)

An event shows on the Map only if it has a `location` string that geocodes to a
precise point inside the Astoria bbox. Many scraped events carry no venue (their
feed omits it). Two curation layers in `data/dev/sources.json` fix that — both
applied by `resolve_locations` in `refresh.py`, just before the geocode stamp:
  - a community's **`venue`** — a fixed address stamped onto any of its events
    that scraped WITHOUT a location (single-venue sources: a museum, a bar, a run
    that always starts at the same spot).
  - top-level **`location_overrides`** — `{community, title_contains?,
    url_contains?, location}`; sets a specific venue by matching an event, for
    sources whose events happen at DIFFERENT places (a walking tour vs. an
    in-house exhibition) or a one-off. An override wins over the `venue` default.

11. **Audit EVERY no-location event — is there really no venue, or a recoverable one?**
   This is a required per-pass check, not just map cosmetics: each event row in the
   calendar now carries a **"see on map" button that only appears when the event is
   pinned**, so an unrecovered location is a visibly missing feature, not a silent gap.
   List the unpinned events after a clean deploy:
   ```bash
   .venv/bin/python -c "import json; d=json.load(open('dist/dev/data/communities.json')); \
   m=[e for e in d['events'] if not e.get('lat')]; print(len(m),'unpinned'); \
   [print(' ',e.get('community'),'|',e.get('location') or '(none)','|',e.get('title'),'|',e.get('url')) for e in m]"
   ```
   **Triage each one — don't just leave it unpinned by default.** WebFetch the
   event/venue page to find where it actually happens (venues are usually stated:
   "Meet at …", "at the Quinn Building"; a single-venue org's address is on its site).
   Classify and act:
   - **Recoverable** (a real Astoria/LIC venue exists, we just didn't capture it):
     - a whole community at one venue → add a **`venue`** to that community;
     - a venue that varies by event → add a **`location_override`** (match on
       `title_contains`/`url_contains`, scoped by `community`).
   - **Genuinely locationless** (an *online*/virtual event, a mobile run with no fixed
     start, "Location is TBD", or an org hosting out of neighborhood) → leave it
     unpinned. Don't invent a location — but say *why* it's staying unpinned so the
     next pass doesn't re-investigate the same ones.
   Use a **street address**, not a bare name — the geocoder rejects Google's
   neighborhood-centroid fallback, so a name it can't place returns nothing.
12. **Geocode + pin:** `make deploy ENV=dev` (applies the new locations) →
    `make geocode ENV=dev` (Google geocodes the new strings into
    `data/dev/venues.json`; `FORCE=1` re-does the whole cache) → `make deploy
    ENV=dev` again to stamp. Re-run the step-9 check; coverage should climb.
    Commit `data/dev/sources.json` + `data/dev/venues.json`.

## Phase 7 — Land it (dev), then offer to promote

13. Final clean `make deploy ENV=dev` — aim for **0 errors** and a sane published
    count (compare to the Phase-1 baseline; a big unexplained drop means Phase 2
    isn't done).
14. Commit the **source** changes (`data/dev/sources.json`, `src/web/`, any
    fetcher edits) in logically-scoped commits. Data (`dist/`) is untracked — don't
    commit it; the reports (`refresh_report.json`, `rule_report.json`) aren't source.
    Summarize for the user: what was fixed, what dropped and why, what new
    sources/calendars were added.
15. **Promotion is the user's call** — dev is where things bake. Once dev looks
    good, *offer* to promote: `make promote-sources` (copies `data/dev/sources.json`
    → `data/prod`, shows the diff), then `make deploy ENV=prod`, and commit
    `data/prod/sources.json`. The frontend needs no separate promotion — `src/web/` is
    unified (one copy), so any `src/web` edit is already live on prod at the next
    `make deploy ENV=prod` (bump the shared `?v=` when you touch style.css/app.js).
    Don't promote automatically. (No service restart needed —
    serve reads `dist/<env>/{web,data}` live.)

## Notes
- **Geocoding backend:** `make geocode` prefers Google when `.geocode.env`
  (`GEOCODER=google` + `GOOGLE_GEOCODING_KEY`) is present, else free Nominatim.
  Google places small POIs Nominatim can't; the bbox + centroid guards keep bad
  matches out (a rejected name returns nothing rather than a wrong pin). See
  Phase 6 for the location-fix workflow.
- Genuinely-empty ≠ broken. The report's `note` is the arbiter; never fabricate
  events or wire a fetcher that returns nothing just to clear a warning.
- Prefer config over code, and a real fetcher over `manual`, every time.
- Reddit sitting under `signal` (rate-limit backoff) and a lone transient render
  miss are normal — don't treat them as breaks.
- **This skill also runs unattended, nightly at 01:30** (`src/curate_job.py`,
  `astoria-calendar-curate.timer`): Phases 1-4 and 6 on dev with the overrides in
  `curate_job.AGENT_PROMPT`, and the runner (not the agent) gates, promotes to prod and
  commits. Read the last few `git log --grep "nightly curate"` bodies before a hand pass:
  their NEEDS A HUMAN lists are the work it couldn't do. Helpers that need no
  `python -c`: `.venv/bin/python src/scripts/curate_brief.py dev` (Phase 1/6 numbers,
  open dupe-queue entries) and `src/scripts/render_probe.py URL --wait SEL --item SEL
  --select SEL` (repair a headless fetch block).
