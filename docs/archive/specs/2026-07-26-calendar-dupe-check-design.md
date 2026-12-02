# calendar-dupe-check — design

**Date:** 2026-07-26
**Status:** Approved, pre-implementation
**Project:** astoria-directory

## Problem

Duplicate events are appearing in the **prod** calendar. The deterministic
dedupe engine (`src/scrapers/normalize.py`, 8 conservative venue-scoped passes
run inside every `refresh.py`) is intentionally never-over-merge, so some real
duplicates slip through — same real-world happening posted under titles/venues
its token/venue heuristics structurally cannot match. `check_dupes.py` only
*surfaces* residual same-date clusters using those same heuristics, so it
inherits the same blind spots and never auto-fixes.

We want an **LLM pass** that catches what the deterministic layer can't, and a
loop that feeds every confirmed dupe **back into the deterministic checker** so
it stays caught on future refreshes — keeping the refresh hot path LLM-free,
exactly as `discover.py` keeps discovery out of the hot path.

## Goals

- LLM finds real duplicates the deterministic passes miss.
- Runs during `curate`, and callable manually as its own skill.
- Each confirmed dupe is resolved by **improving the deterministic checker**
  (preferred), falling back to a targeted manual override only for true one-offs.
- **No dupes remain by the end** — the loop re-scans until clean.

## Non-goals

- LLM in the `refresh.py` hot path (stays deterministic).
- Unit-testing the nondeterministic LLM finder itself.
- Auto-touching prod without an explicit promote step.

## Decisions (from brainstorming)

1. **Resolution model:** prefer generalizing a `normalize.py` rule/tunable
   (guarded by `test_dedupe.py`); fall back to an explicit manual merge/suppress
   override only for one-offs no safe rule can catch.
2. **LLM input scope:** independent same-date scan — feed the LLM the calendar
   grouped by date (chunked by week), it finds dupe groups on its own, including
   pairs the deterministic clustering never flagged.
3. **Fix-loop autonomy:** apply resolutions, test-guarded, re-scan, loop until
   clean. A rule change that trips a safety/over-merge test is reverted and
   downgraded to a targeted override. Ends with a summary of what changed.
4. **Prod policy — confidence-gated:** a **confident** resolution is pushed all
   the way to prod automatically so the live dupe clears now; a **not-confident**
   one is staged in **dev only** and surfaced at the next `curate` pass for human
   judgement. (Replaces the earlier "dev-first, always offer to promote" plan.)

## Architecture

Finder script + orchestrating skill, mirroring the `discover.py` (script) ⊂
`curate` (skill) split. The LLM lives only in the finder; all mutation and
judgement lives in the skill loop.

### 1. `src/dupescan.py` — the LLM finder (pure discovery, zero mutation)

Mirrors `discover.py`. Behavior:

- Reads the built `dist/<env>/data/communities.json` for the target env.
- Keeps only **future dates** that have **≥2 events**; groups events by date;
  chunks by ISO week (skip weeks with no multi-event day).
- Shells out `claude -p` per chunk, reusing `discover.py`'s `resolve_claude()` /
  `run_claude()` invocation pattern (`--allowedTools` minimal or none needed —
  no web tools required; `--output-format text`; timeout) and its tolerant
  JSON-extraction (`parse_candidates`-style: strip fences, whole-text JSON, then
  first balanced `[...]`).
- Prompt template: **`src/prompts/dupes.md`**.
- Writes **`data/<env>/dupe_scan_report.json`** (or alongside existing reports —
  match where `refresh.py`/`check_dupes.py` write). Each confirmed dupe group:
  ```json
  {
    "date": "YYYY-MM-DD",
    "members": [
      {"title": "...", "community": "...", "time": "...",
       "url": "...", "source_url": "..."}
    ],
    "keep": 0,                       // index of member to keep (authoritative url)
    "generalizable": true,           // vs. one-off
    "reason": "why these are the same real-world event"
  }
  ```
- Makefile targets: `make dupe-scan ENV=…` and `make dupe-scan-dry` (mirrors
  `discover` / `discover-dry`; saves a raw dump for `--from-raw` reuse).

### 2. `src/prompts/dupes.md` — the finder prompt

Conservative judgement:

- Flag only the **same real-world happening** (same org/venue, same date, same
  actual event) — e.g. subtitle variants, a group's event listed by both the
  group and its host venue, an aggregator re-post of a venue's own post.
- **Never** merge distinct instances of a series or similar-but-different classes
  (explicit guard: "Kids Art Class" vs "Kids Music Class" are NOT dupes).
- Output per group: members, `keep` pick, `generalizable` vs `one-off`, and a
  one-line `reason`.
- Sees the full day (cross-venue) so venue-posted-vs-aggregator dupes surface.

### 3. `dupe_overrides` — the override fallback (new mechanism)

None exists today (`sources.json` has `manual_events` and `location_overrides`
only). Add a top-level **`dupe_overrides`** array in `data/<env>/sources.json`
(env-scoped), applied by a new **early** pass `apply_dupe_overrides(events,
report)` in `normalize.py` (run before the token/venue passes so downstream sees
fewer events). Two forms:

- **merge** — declare N events the same real-world event; keep the one with the
  authoritative URL, drop the rest.
- **suppress** — drop a specific known-bad copy (e.g. an aggregator's).

**Identity key:** `{date, source_url}` — the most durable identity across
re-scrapes (title/time drift between runs). Entries that match nothing are
**logged** so stale overrides are visible as they age out. The pass gets its own
cases in `test_dedupe.py`.

### 4. `.claude/skills/calendar-dupe-check/SKILL.md` — the loop

Scoped to astoria-directory. Invoked via `/calendar-dupe-check`, by asking, or
by `curate`. Steps:

1. `make deploy ENV=<env>` — fresh built data.
2. `make dupe-scan ENV=<env>` — read `dupe_scan_report.json`.
3. For each confirmed group, **prefer rule**: edit a `normalize.py` pass or
   tunable to catch the pattern, run `python src/scripts/test_dedupe.py`.
   - Tests pass + target merges cleanly → keep the change **and add a regression
     case** in `test_dedupe.py` for the new pattern.
   - Trips a safety/over-merge test, or would over-merge → **revert**, add a
     `dupe_overrides` entry instead (§3).
4. **Confidence gate** — classify each resolution:
   - **Confident** → push to prod automatically (clear the live dupe now):
     - a rule change that passes the **full** `test_dedupe.py` suite (incl.
       no-over-merge safety cases) and, on re-deploy, drops only the intended
       dupe(s) with no unexpected collateral; **or**
     - an override whose members are unmistakably the same event and whose
       keep-pick is unambiguous.
     - Action: commit the rule change + `make deploy ENV=prod`; and/or add the
       override to prod (`make promote-sources` → `make deploy ENV=prod`).
   - **Not confident** → stage in **dev only**, defer to curate:
     - rule reverted for over-merge risk *and* the override is ambiguous (unclear
       same-ness or unclear which to keep), or the LLM's reasoning is borderline.
     - Action: add a **dev-only** `dupe_overrides` entry (or leave the group
       untouched) and record it in a `needs_review` list the curate audit reads.
5. Re-run `make deploy ENV=<env>` + `make dupe-scan ENV=<env>` (and
   `make check-dupes ENV=<env>`) → loop until no confident dupes remain
   (not-confident ones are parked as deferred, not treated as failures).
6. Summarize what changed (rules touched, overrides added + which env, regression
   cases added, items deferred to curate).

**Deferred-item surfacing:** not-confident groups are written to a
`needs_review` section of `dupe_scan_report.json` (or a sibling
`dupe_review_queue.json`). Curate Phase 4 reads it and raises each as a human
judgement call.

**Env:** defaults to `dev`, mirroring the Makefile `ENV` convention. Note:
`normalize.py` rule changes are code (env-agnostic — take effect on both envs'
next refresh/redeploy), so a confident rule fix reaches prod via commit +
`make deploy ENV=prod`; `dupe_overrides` are env-scoped data, promoted dev→prod.
**Open impl detail:** confirm which branch prod deploys from, so a confident rule
change lands where prod's refresh actually reads it (see Open risks).

### 5. Curate integration

Fold into existing **Phase 4 (Audit: duplicates & links)**, immediately after
the deterministic `make check-dupes ENV=dev` (step 7): curate invokes this
skill's loop. No new phase. The skill remains fully usable standalone. Curate
Phase 4 also drains the **`needs_review` queue** — the not-confident dupes the
autonomous runs parked in dev — presenting each for human judgement (promote to
prod, adjust, or dismiss).

## Testing

- Finder (`dupescan.py`) is nondeterministic → not unit-tested. Its output
  format / chunking / report-writing helpers can have light tests.
- **Every deterministic change the finder motivates gets a `test_dedupe.py`
  case** — this is the durable safety net against both regressions and
  over-merges.
- `apply_dupe_overrides` gets dedicated tests (merge keeps authoritative URL;
  suppress drops the right one; stale entry matches nothing and is logged).

## Open risks

- **Override key durability:** `{date, source_url}` assumes `source_url` is
  populated and stable for dupe-prone sources (aggregators especially).
  Confirmed acceptable; stale entries are logged, and overrides are the rare
  fallback, not the primary path.
- **LLM cost:** bounded by scanning only future multi-event dates, chunked by
  week, skipping empty weeks.
- **Prod deploy source:** auto-fixing prod with a confident *rule* change assumes
  the change is committed to whatever branch/tree prod's refresh runs from. Must
  confirm prod's deploy source (master vs. a deployed checkout) so the change
  actually reaches prod, and decide whether the skill commits + deploys directly
  or requires the change to be on the prod branch first.
- **Autonomous prod writes:** the confidence gate is what makes unattended
  prod fixes safe — the full `test_dedupe.py` suite (incl. no-over-merge cases)
  is the hard gate for rule changes, and overrides only touch an exact
  `{date, source_url}` pair. Anything short of that is deferred, never pushed.
