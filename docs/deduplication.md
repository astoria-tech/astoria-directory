# Deduplication

The same event often reaches the calendar three ways: the venue's own calendar,
a neighborhood aggregator, and one or more Instagram roundup accounts. Titles
differ ("Trivia" vs "Trivia Night | Prizes!"), venue names differ ("SingleCut
Beersmiths (@singlecutqns)" vs "SingleCut Beersmiths"), and times are sometimes
missing. This document covers how duplicates are removed and how the remaining
ones are found and fixed.

There are three layers:

1. **Deterministic passes** in `src/scrapers/normalize.py`, run on every
   refresh. Conservative by design.
2. **Curated `dupe_supersedes` rules** in `sources.json` for cases no safe
   general rule can catch.
3. **Audits** that find what is left: a deterministic check (`check-dupes`), an
   LLM scan (`dupe-scan`), and an optional daily job that fixes confident cases
   behind a test gate.

## Principles

- **Never merge two different events.** A visible duplicate is a cosmetic
  problem. A merged-away event is a missing event. Every pass is tuned toward
  leaving things apart.
- **Keep the authoritative copy.** Events are processed in `sources.json` order
  and most passes keep the first copy, so a venue's own source listed before an
  aggregator wins. Where a pass keeps the fuller title instead, that is stated
  below.
- **Keying only.** Normalization (dropping "at <venue>", borough suffixes,
  ordinals) is used to compare events. It never changes what is displayed.
- **Every merge is logged** to `dist/<env>/data/dedupe_report.json` as
  `{method, dropped, kept}`.

## Normalization helpers

| Helper | What it does |
|---|---|
| `normalize_title` | Lowercases, folds possessives, strips punctuation. Drops a trailing "at/@ <venue>" only when it names the event's own community. Optionally drops a trailing "\| tagline". Joins digit-adjacent spaces ("Grove 34" = "Grove34"). |
| `venue_key` | Normalizes a venue or community: resolves `venue_aliases`, drops "(@handle)" and other parentheticals, drops a trailing borough word (QNS, Queens, Astoria, LIC, NYC), folds street ordinals ("31 Ave" = "31st Ave"), collapses dotted acronyms ("Q.E.D." = "QED"), drops trailing venue-type words ("Beer Bar & Grill") while more than two words remain. |
| `significant_tokens` | Significant title words: four or more characters, not a stopword. A mixed alphanumeric word also contributes its letters ("grove34" adds "grove"). A bare "fest" is read as "festival". |
| `fused_match` | Matches a run-together name to its spaced form ("CatVideoFest" and "Cat Video Fest"). Used only by the curator pass and the audit. |
| `times_close` | Two times within 60 minutes, or either missing. "Close time" in the table below means this. `dedupe_primary`'s cross-venue check is stricter: both times must be present. |

## The pass chain

`refresh.py` runs these in order. Passes 1 and 2 see every event; the rest see
dated events inside the 10-week window.

| # | Pass | Scope | Merges when | Keeps |
|---|---|---|---|---|
| 1 | `apply_dupe_supersedes` | Curated | A `defer` selector matches and its `keep` is present (see below) | The keeper |
| 2 | `dedupe` | Same venue, same date | Identical `event_key`: subtitle-stripped normalized title + date + `venue_key` | First copy |
| 3 | `suppress_recurring_dups` | Same community | A dated event falls on a recurring rule's weekday, within an hour, sharing a significant title word | The rule |
| 4 | `dedupe_title_date` | Any venue | Same normalized title (subtitle kept) and date | First copy |
| 5 | `dedupe_subset` | Same venue, date, close time | One title's tokens are a subset of the other's | Earlier source (sources.json order) when the copies come from different sources; otherwise the fuller title |
| 6 | `dedupe_fuzzy` | Same venue, date, close time | At least 3 shared tokens and the smaller title at least 60% contained | Fuller title |
| 7 | `dedupe_primary` | Any venue, same date | Subtitle-stripped titles have identical token sets of at least 3 tokens, and across venues both start times are present and within 60 minutes; or, at the same exact minute, one full title's tokens are a subset of the other's with at least 4 in the smaller | Fuller title |
| 8 | `dedupe_same_source` | Same venue, date, time | Same social permalink (Instagram post, Facebook event) | Fuller title |
| 9 | `dedupe_same_account` | Same venue, date, exact minute | Same Instagram account, different posts | Fuller title |
| 10 | `dedupe_curators` | Same venue, date, exact minute | Two different curator accounts, at least 2 shared tokens or a run-together name match | Fuller title |
| 11 | `prefer_primary_over_curator` | Same venue, date, exact minute | A curator copy and a primary account's copy, at least 2 shared tokens or a name match | The primary |
| 12 | `cap_series` | Same community and title | More than 8 instances | The 8 soonest |

After retention adds back started events from the previous run, supersedes,
`dedupe_title_date` and `dedupe_fuzzy` run again so a fresh copy always beats a
remembered one.

Notes on specific passes:

- **Why the 3-token floor.** "Kids Art Class" and "Kids Music Class" at one
  venue at one time share only {kids, class}. Two tokens is not enough evidence
  from titles alone.
- **Why the equality branch checks times across venues.** "Night" is a
  stopword, so "Halloween Costume Party" at one bar at 9 PM and "Halloween
  Costume Party Night" at another at 6 PM have identical token sets. Across
  venues, the start time is the only evidence besides the title, so both times
  must be present and within an hour. A missing time does not count as a match
  here, unlike in `times_close`. At the same venue there is no time check.
- **Why the cross-venue subset branch needs 4 tokens.** There is no venue guard,
  so the exact start minute and a fourth distinctive word carry the evidence.
  "Halloween Costume Party" at one bar and "Halloween Costume Party Contest" at
  another at 9 PM are two parties. Host-vs-organizer pairs with only 3 tokens
  ("6th Annual Astoria Park Pumpkin Smash") still need a supersede.
- **Why the curator passes can use 2 tokens.** Their extra evidence is
  provenance (an account known to re-post) plus an exact venue and minute match.
  Different events at a busy venue rarely start on the same minute and share
  words.
- **`dedupe_same_source` is limited to social permalinks.** Some calendars reuse
  one URL for every event, and two screenings at the same time must stay apart.
- **Same event in two languages** is not handled by dedupe. The `socrates`
  fetcher drops Spanish-language duplicates at the source (`english_only`).

## Curated supersede rules

`dupe_supersedes` in `sources.json` handles duplicates that no safe general rule
can catch: a paraphrased roundup post, a venue listed under two different
names, an event re-posted with a different time.

```json
"dupe_supersedes": [
  {"keep":  {"community": "Astoria Farmers Market"},
   "defer": {"community": "31st Ave Open Street", "title_contains": "Farmer"},
   "reason": "standing: aggregator copy of the market's own weekly listing"},
  {"keep":  {"date": "2026-07-26", "community": "Open Streets", "title_contains": "Teach-In"},
   "defer": {"date": "2026-07-26", "community": "31st Ave Open Street", "title_contains": "Koshari"},
   "reason": "one-off: same post extracted under two venue labels"}
]
```

- Selectors match on `date`, `source_url` (substring), `community`
  (normalized-equal) and `title_contains` (substring). Every key given must
  match.
- The `defer` copy is dropped only while a `keep` event is present. If the
  keeper's source stops listing the event, the deferred copy comes back. A rule
  can never remove coverage.
- **Standing rules** (no `date` in `keep`) are date-paired: a deferred copy is
  dropped only when a keeper exists on the same date.
- **`"same_time": true`** (on the rule, beside `keep` and `defer`) also requires a
  keeper at the same date and start minute. Use it for a venue-wide rule with no
  `title_contains`, where an aggregator re-posts a venue's whole program under
  another venue name and reworded titles. Events the venue doesn't list itself
  still publish.
- **One-off rules** pin a `date`. Expired one-offs are harmless.
- Always write a `reason`.

Prefer a general rule in `normalize.py` when a whole class of duplicates shares
a pattern, and a supersede when it is a one-off.

## Finding residual duplicates

### `make check-dupes` (deterministic)

`src/scripts/check_dupes.py` reads the deployed `communities.json` and flags
same-date pairs that look like one event but were left apart:

- identical normalized title at the same venue;
- identical distinctive title (2 or more significant tokens) at different venues;
- at least 3 shared tokens, 60% Jaccard overlap and times within 90 minutes;
- same venue and exact minute with 2 shared tokens or a run-together name match.

Pairs are grouped into clusters and written to `dupe_check_report.json`. It
errs toward surfacing. Some clusters are always genuinely different events at
one venue and time, and stay flagged.

### `make dupe-scan` (LLM, read-only)

`src/dupes_scan.py` sends the upcoming calendar to the Claude CLI one ISO week
at a time (only dates with two or more events) using `src/prompts/dupes.md`.
The model returns groups with `members`, `keep`, `generalizable` and `reason`.
Results go to `dupe_scan_report.json`. Nothing is changed.

The call is stripped down: no tools, no settings files, no MCP servers, no
session persistence, and a short system prompt. It is pinned to a Sonnet model.
`make dupe-scan-dry` prints findings without writing the report.

### The `calendar-dupe-check` skill

`.claude/skills/calendar-dupe-check/SKILL.md` is the interactive loop for a
Claude Code session:

1. `make deploy ENV=dev`.
2. Run both finders.
3. For each confirmed group, prefer a rule change in `normalize.py` with a
   regression test and a matching no-over-merge test in `tests/test_dedupe.py`.
   If the change trips any existing safety case, revert it and add a
   `dupe_supersedes` entry instead.
4. Redeploy and rescan until nothing confident remains.
5. Push confident fixes to prod. Append uncertain groups to
   `data/dev/dupe_review_queue.json` for a person to decide.

## The daily self-healing dupe job

`make dupes-job` (scheduled daily at 05:00 by `astoria-calendar-dupes.timer`)
runs the skill unattended, with a deterministic runner around it.

**Runner sequence** (`src/dupes_job.py`, gate logic in `src/dupes_gate.py`):

1. Abort if the git working tree is dirty. Rollback is `git reset --hard`, so
   running dirty would destroy uncommitted work.
2. Record `HEAD`, deploy dev and prod, and record each environment's dated event
   count and `check-dupes` cluster count.
3. Run a headless Claude agent (`claude -p`, pinned to a Sonnet model,
   40-minute timeout) with instructions to use the skill on **dev only**, keep
   the official source over the aggregator, not commit, and not touch prod. The
   agent is least-privilege: `--permission-mode dontAsk` (nothing not
   pre-approved runs, no `acceptEdits` blanket), `--strict-mcp-config` (no MCP
   servers), and an explicit allow-list — read-only `Read`/`Glob`/`Grep`, the
   `calendar-dupe-check` skill, `Edit` scoped to exactly the files it may change
   (below), and `Bash` scoped to the specific `make`/test/`git status`/`git
   diff` commands the skill's loop uses. It has no general `Bash` or `Write`.
4. If the agent committed anyway, soft-reset those commits into the working
   tree. If nothing changed, finish as a no-op.
5. **File-scope gate.** Check that the agent only changed the files it is
   allowed to change: `data/dev/sources.json`, `data/dev/dupe_review_queue.json`,
   `src/scrapers/normalize.py` and `tests/test_dedupe.py` (`dupes_gate.py`'s
   `AGENT_WRITABLE`). Anything else rolls the run back with a `scope` status —
   the loudest kind of rollback, since it means the agent strayed outside its
   allow-list.
6. **Gate dev.** Redeploy dev, then require all three:
   - the dedupe test suites pass;
   - `check-dupes` reports no more clusters than before the run;
   - dated event count dropped by no more than 8.
7. **Promote and gate prod — the runner does this, not the agent.** The agent
   never touches prod; after dev gates green the runner itself runs `make
   promote-sources`, deploys prod, and applies the same cluster and event-count
   checks.
8. Commit everything only after both environments pass, as a single commit
   scoped to the exact paths the job is allowed to touch (`dupes_gate.py`'s
   `COMMIT_PATHS`: the agent-writable files, the geocode-cache files
   `data/{dev,prod}/venues.json`, and `data/prod/sources.json`) — never a bare
   `git commit -a`. Any failed gate runs `git reset --hard` to the recorded
   `HEAD`, `git clean -fd`, and redeploys both environments.

The cluster check compares counts rather than requiring zero, because the audit
always carries a few standing false positives.

**Outputs.** The agent transcript is written to `dist/dev/data/dupes_job.log`.
If `KUMA_PUSH_URL` is set in `.notify.env`, the runner pushes a one-line status:
up for a fix or a quiet day, down for a rollback or a dirty-tree abort.

**Requirements.** An authenticated Claude Code CLI for the service user. The job
never pushes to a git remote.

**Dry run.** `make dupes-job-dry` deploys dev and runs both finders without
changing anything.

## Things to watch

- **Anything that writes tracked files on a timer must commit its own changes.**
  Otherwise the dupe job sees a dirty tree and skips its run. The refresh
  commits geocode-cache growth and discovery commits its finds for this reason
  (set `ASTORIA_NO_AUTOCOMMIT=1` to disable).
- **When a website source replaces an Instagram account, remove the account**
  from the Instagram extractor. Keeping both manufactures title-variant
  duplicates. Keep both only if each carries events the other does not.
- **Curator re-posts of a website-sourced event** are not caught by the curator
  passes (those compare Instagram copies). Use a supersede.

## Rule-hardening backlog

Candidate `normalize.py` rules that would let the deterministic pipeline catch
classes now handled by `dupe_supersedes`. None is a commitment. The obvious
version of each one over-merged distinct events, so each needs its own
over-merge review (run it through the `calendar-dupe-check` loop) before it
ships.

### 1. Trailing parenthetical on an aggregator title

- **Example:** `Astoria Farmers Market` vs `Astoria Farmers Market (31st Ave
  Open Street Sunday programming)`.
- **Candidate:** strip a trailing `(...)` in `normalize_title`'s equality output,
  next to the existing `at <venue>` and `| subtitle` strips, so these fold in
  `dedupe_title_date`.
- **Risk:** a trailing parenthetical can distinguish events: `(Day 3)`, `(21+)`,
  `(SOLD OUT)`, `(rain date)`. Needs no-over-merge tests for those.

### 2. Same-venue label variant (`& Cafe` co-name suffix)

- **Example:** `Stuart Cinema` vs `Stuart Cinema & Cafe`. `venue_key` differs,
  so the venue-scoped passes never compare them.
- **Candidate:** fold a trailing `& <name>` in `venue_key`.
- **Risk:** two distinct venues can differ only by a trailing `& X`. A
  `venue_aliases` entry or `location_override` may be safer than a general rule.
- **Handled today by:** a supersede.

### 3. Cross-venue, same social permalink, near-identical title

- **Example:** `Food of the Masses Pop-up: Koshari & Kitchari` at 31st Ave Open
  Street vs `… / Teach-In: …` at Open Streets. Same Instagram permalink and
  time, different venue labels.
- **Candidate:** in `dedupe_same_source`, merge across venue labels when
  permalink, date and time match and the token sets are near-identical: at least
  3 shared and a symmetric difference of 2 or fewer.
- **Risk:** the 3-shared-only version over-merged distinct "Summer Block Party"
  roundup entries, and 60% containment also over-merges. The symmetric-difference
  guard separates the real case (difference 1) from the block-party trap
  (difference 5). Still run the adversarial review.
- **Handled today by:** a supersede.

### 4. Roundup post re-listing venue events (systemic)

- **Example:** one open-street roundup post attributing Trash Club, Farmers
  Market and NY Show Place events to their venues, each duplicating the venue's
  own post.
- **Candidate:** add the roundup account to the `ig-events` source's
  `fetch.curators` so `prefer_primary_over_curator` drops its re-posts.
- **Risk:** that pass requires same venue, exact minute and 2 shared tokens,
  which these fail (different venue labels and titles). Loosening the guards, or
  a roundup-aware variant, risks collapsing different roundup entries.
- **Handled today by:** per-event supersedes.
