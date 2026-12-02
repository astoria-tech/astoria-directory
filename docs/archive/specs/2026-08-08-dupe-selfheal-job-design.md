# Self-healing duplicate job — design

Date: 2026-08-08
Status: approved (design), pending spec review

## Problem

The calendar's dedupe is a stack of eight conservative, deterministic passes
(`normalize.py`) plus a human-adjudicated audit (`make check-dupes`). That stack
catches the overwhelming majority of duplicates, but two classes keep slipping to
the live calendar and getting spotted by hand:

1. **Keying-gap dups** — the same event under a spelling the passes can't bridge.
   The recurring failure mode: one difference silently disables every venue-scoped
   pass at once (numbered-street ordinals, digit spacing, dotted acronyms, and most
   recently *run-together vs spaced names* — `CatVideoFest` vs `Cat Video Fest`,
   `astoriazineclub` vs `Astoria Zine Club`). Each has been closed by hand.
2. **Semantic dups** — the same happening described in genuinely different words
   ("Astoria Zine Club 2nd Birthday" vs "astoriazineclub 2-year celebration"). No
   deterministic key can safely merge these; only a reader recognizes them.

We already have an LLM finder (`src/dupescan.py`, `make dupe-scan`) that surfaces
these — but it is read-only and unscheduled. This project's firm rule is **the LLM
stays out of the runtime hot path**: the served calendar is built by deterministic
code with no LLM in the loop.

## Goal

A **daily self-healing job** that does automatically what a maintainer does by hand:
find a residual duplicate, write the *minimal deterministic fix* (a data rule, or a
keying change + test), prove it green, and ship it. The LLM writes deterministic
code/rules and then steps out — the runtime stays LLM-free. Most days it finds
nothing and exits silently.

Non-goals: the runtime never calls an LLM; the job never invents new sources (that's
`discover.py`); it never merges anything it is not confident about.

## Detection

- **Scope:** the whole published window (~10 weeks), grouped **per day**.
- **Signal:** within a day, **same or close start time is the strong duplicate
  signal**. The LLM asks, for the events sharing a day (and especially a time slot):
  "are any of these the *same real-world happening*?" — same organizer/venue/event,
  even if title wording, listing venue, or source differ.
- **Two finders, complementary:**
  - `make dupe-scan ENV=dev` — the LLM finder. Catches **semantic** dups that share
    no keyable tokens.
  - `make check-dupes ENV=dev` — the deterministic audit. Catches **keying-gap**
    residuals cheaply (now includes the run-together-name match added 2026-08-08).
- **Conservatism is the default** (unchanged from `prompts/dupes.md`): different
  instances of a recurring series are not dups; similar-but-distinct events
  ("Kids Art Class" vs "Kids Music Class") are not dups; if unsure, leave it.

## Keep-selection: official source wins

When a duplicate is confirmed, **keep the official source and drop the
aggregator/curator copy** — the same authoritative-over-aggregator priority the
pipeline already encodes via source order. Classification:

- **Official / authoritative:** the copy whose `url` is on the venue's own domain
  (e.g. `movingimage.org`, `grove34.com`), or whose source is the venue's own feed
  (its category sits before `media` in `sources.json` order).
- **Aggregator / curator:** an instagram/facebook social permalink; a copy whose
  `_ig_source` is in the ig-events `fetch.curators` list (`weheartastoria`,
  `astorialive`); or an events-aggregator feed.

Both fix types below encode official-wins: a supersede rule sets `keep` = official /
`defer` = aggregator; a code fix keeps the fuller title from the earlier (official)
source, which source order already guarantees.

## Fix policy: rule first, code if general

Driven by the `generalizable` flag `dupescan.py` already emits per group:

- **One-off (`generalizable: false`)** → add a `dupe_supersede` keep/defer rule to
  `data/dev/sources.json`, applied by the existing `apply_dupe_supersedes` (which has
  a coverage-preserving fallback: if the keeper is absent on some date, the deferred
  copy survives, so a rule never blanks a date's only listing).
- **A whole class (`generalizable: true`)** → a keying fix in `normalize.py`
  (additive augmentation, never a destructive strip — the lineage rule) **plus a
  regression test** in `test_dedupe.py` covering both the merge and a no-over-merge
  safety case.

## The loop (`src/prompts/dupe_fix.md`, run by the agent)

1. `make deploy ENV=dev` (fresh data).
2. Run both finders. Build the confirmed-dup list (skip anything in the adjudication
   memory, below).
3. For each confirmed dup: apply the minimal fix (rule or code+test) per the policy,
   encoding official-wins.
4. **Test gate:** run the suite (`make test-dedupe` + `test-dupescan`, and
   `test_schedule`/`test_pages` if code changed). **Red → `git checkout .` to revert
   everything, log, exit. No deploy.**
5. Green → `make deploy ENV=dev`; re-run both audits to confirm the target dup is gone.
6. **Collateral-merge check:** diff `dedupe_report.json` before/after a code fix — the
   change must drop *only* the intended dup(s). Unexpected extra merges → revert +
   notify, do not deploy.
7. **Prod-on-green gate:** only if the suite is green AND dev `check-dupes` is clean →
   `make promote-sources` (for rule changes; code is shared `src/`), `make deploy
   ENV=prod`, `make svc-restart ENV=prod` only if `serve.py` changed.
8. `git commit` each fix with a descriptive message (one revert away).
9. Record adjudications; write the run summary + notify.

## Components

- **`systemd/astoria-calendar-dupes.{service,timer}`** — daily (~05:00, after the
  refresh timers), the installing user, `Persistent=true`, generous `TimeoutStartSec`
  (code+test+deploy can take minutes). Dev-scoped, mirrors the `discover` unit.
- **Runner** (`src/dupes_job.py` or a shell script) — invokes headless agentic Claude
  (`claude -p` with Edit/Bash/Read, cwd = repo) carrying `prompts/dupe_fix.md`, with a
  wall-clock timeout; full transcript to `dist/dev/data/dupes_job.log`. Auth reuses the
  `claude` CLI path `discover`/`dupe-scan` already use.
- **`src/prompts/dupe_fix.md`** — the agentic instruction encoding the loop, the
  keep-rule, the fix policy, and the conservatism bar.
- **Adjudication memory** (`data/dev/dupe_adjudications.json`, tracked) — pairs the LLM
  decided are *not* dups, so it stops re-examining them daily (no churn, no repeated
  commits). Also logs fixes applied. Keyed on a stable (date, title, venue) signature.
- **Notify** — a logged run summary always; on any prod change or any failure, a
  one-line status to the existing uptime-kuma alerting (a push/heartbeat monitor —
  reuses fleet alerting, no new SES identity needed).

## Safety rails (recap)

1. **Test-suite kill switch** — nothing deploys unless the full regression suite is
   green; every fix must add a test. A bad over-merge would have to pass the existing
   "different events must NOT merge" safety tests to slip through.
2. **Collateral-merge check** — a code fix must drop only its intended dup(s).
3. **Dev-first, prod-on-green** — prod only ever receives test-passing, audit-clean
   changes.
4. **Git-committed, revertible** — every change is one `git revert` away.
5. **Adjudication memory** — no daily churn re-litigating settled non-dups.
6. **Coverage-preserving supersede fallback** — a rule never blanks a date's only copy.

## Testing the job itself

- Runner + adjudication-memory logic (signature keying, skip-list read/write, summary
  assembly) get unit tests.
- The runner supports a **`--dry-run`** mode: run both finders, print the fixes the
  agent *would* make, write nothing, deploy nothing — for verifying the prompt safely.

## Open / deferred

- Email (vs the uptime-kuma one-liner) would need a per-service SES identity for the
  calendar (the fleet's per-service-sender rule); deferred unless the log + push proves
  insufficient.
