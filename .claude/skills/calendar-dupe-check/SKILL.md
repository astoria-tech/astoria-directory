---
name: calendar-dupe-check
description: LLM pass that finds calendar duplicates the deterministic dedupe missed, then closes the loop — improve the deterministic checker (rule preferred, manual override fallback), re-scan, and push confident fixes to prod. Use when the user sees duplicate events, says "check for dupes", "dedupe the calendar", or from within the curate pass. Scoped to ~/projects/personal/astoria-directory.
---

# calendar-dupe-check

Find duplicate events the deterministic passes miss, then make each one stay
gone. Prefer improving the deterministic checker; fall back to a manual override
only for true one-offs. Loop until no confident dupes remain.

**Default ENV is `dev`.** Work on dev, verify, then push confident fixes to prod.

## The loop

1. **Fresh data:** `make deploy ENV=dev`.
2. **Find:** `make dupe-scan ENV=dev`, then read `dist/dev/data/dupe_scan_report.json`.
   Each group has `members` (full events), `keep`, `generalizable`, `reason`.
   Also run `make check-dupes ENV=dev` and fold in anything it flagged that the
   LLM missed.
3. **Resolve each confirmed group — prefer a RULE:**
   - Edit a pass in `src/scrapers/normalize.py` to catch the pattern (see the
     ten passes; adjust the closest one, e.g. `dedupe_fuzzy` or
     `dedupe_primary`). The audit's own thresholds (`MIN_SHARED` in
     `src/scripts/check_dupes.py`) are not yours to change.
   - Run `make test-dedupe`. If it passes AND merges only the intended dup(s):
     **add a regression case** to `tests/test_dedupe.py` for the new
     pattern (a merge case) AND a matching no-over-merge safety case, then
     re-run `make test-dedupe`.
   - If it trips ANY existing safety case, or would over-merge distinct events:
     **revert the rule change** and use a supersede entry instead.
   - **Supersede fallback (the long tail rules can't safely catch):** add a
     `dupe_supersedes` entry to `data/dev/sources.json` — name the authoritative
     listing (`keep`) and the copy to hide (`defer`); the deferred copy is dropped
     while the keeper is present and RESURFACES if the keeper's source ever stops
     listing it (see forms below). Prefer a standing rule (omit `date`) for a
     recurring double-listing; add `date` only for a true one-off.
4. **Re-verify:** `make deploy ENV=dev` → `make dupe-scan ENV=dev` →
   `make check-dupes ENV=dev`. Repeat from step 3 until no confident dupes
   remain.

## Confidence gate (what reaches prod)

For each resolution, classify:

- **Confident → push to prod now:**
  - a rule change with the FULL `make test-dedupe` suite green (incl. every
    no-over-merge safety case) and the re-scan showing the target gone with no
    unexpected drop in total event count; **or**
  - a supersede entry whose `keep`/`defer` events are unmistakably the same
    happening and whose authoritative pick is obvious.
  - Action:
    - rule fix: `git commit` the normalize.py + test_dedupe.py change, then
      `make deploy ENV=prod` (this rsyncs src → dist/prod and refreshes).
    - supersede entry: `make promote-sources` then `make deploy ENV=prod` — but
      if `data/dev/sources.json` carries unrelated uncommitted WIP, add the entry
      straight to `data/prod/sources.json` instead of promoting (promote copies the
      whole dev file).
- **Not confident → defer to curate:**
  - a rule reverted for over-merge risk AND an ambiguous supersede (unclear the
    two are the same, or unclear which is authoritative), or the finder's `reason` is weak.
  - Action: leave it in dev only (no prod deploy) and append the group to
    `data/dev/dupe_review_queue.json` as:
    ```json
    {"date": "...", "members": [{"title","community","time","url","source_url"}],
     "reason": "why it's a suspected dup", "why_deferred": "why it wasn't auto-fixed",
     "deferred_on": "YYYY-MM-DD"}
    ```
    (create the file as a JSON list if absent; append otherwise).

## dupe_supersedes forms (in sources.json)

Each rule: `keep` (authoritative) + `defer` (hide while keeper present, resurface if
it's gone) + `reason`. Selectors match on any of `date`, `source_url` (substring),
`community` (normalized-equal), `title_contains` (substring); every field given must
match. Omit `date` for a standing rule.

```json
"dupe_supersedes": [
  {"keep": {"community": "Astoria Farmers Market"},
   "defer": {"community": "31st Ave Open Street", "title_contains": "Farmer"},
   "reason": "standing: aggregator copy of the market's own weekly listing"},
  {"keep": {"date": "2026-07-26", "community": "Open Streets", "title_contains": "Teach-In"},
   "defer": {"date": "2026-07-26", "community": "31st Ave Open Street", "title_contains": "Koshari"},
   "reason": "one-off: same Food of the Masses IG post extracted under two venue labels"}
]
```

## Finish

Summarize: rules touched (+ regression cases added), overrides added (+ which
env), what was deployed to prod, and what was deferred to the review queue.
Never push a fix to prod that isn't `test-dedupe`-green.
