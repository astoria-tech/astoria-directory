# Operations

Day-to-day upkeep. Most of it is reading reports and editing
`data/dev/sources.json`. Do the work on dev, then promote (see
[deployment.md](deployment.md#promoting-dev-to-prod)).

All commands run from the repo root. `ENV` defaults to `dev`. The audits read
the deployed `dist/<env>/data/communities.json`, so deploy first.

## The refresh report

Every refresh classifies each source and writes
`dist/<env>/data/refresh_report.json`.

```bash
make refresh-report ENV=dev
```

| Status | Meaning |
|---|---|
| `ok` | Returned events |
| `empty` | An event fetcher returned nothing. The note says why. |
| `error` | The fetch failed or timed out. The note has the exception. |
| `signal` | A freshness-only source (`rss`, `reddit`) or a fetcher that returned only a last-activity date |
| `manual` | Not scraped |

"Parser problems" at the top are event fetchers in `error` or `empty`. The same
count appears in `communities.json` under `refresh.parser_problems`.

**Empty is not always broken.** Read the note:

- `upcoming=0, past=12` on a Squarespace source: the collection works and has
  nothing scheduled. Leave it.
- `0 VEVENTs`, `no Event JSON-LD`, `rendered but no events parsed (N items;
  check selectors)`: likely broken.

Reddit sources show `signal` most of the time. Reddit allows about one
anonymous request per 30 seconds, so each run fetches one subreddit (rotating)
and the rest keep their last value.

`dist/<env>/data/dedupe_report.json` lists every merge the run made.
`dist/<env>/data/regenerate.log` has the run log.

## When a source breaks

1. **Rule out a flake.** Headless renders sometimes capture a page before it
   finishes loading. Run `make refresh ENV=dev` again. If it recovers, add or
   tighten `wait_for` and `min_count` on the real content selector.
2. **Look at the live page.**

   ```bash
   .venv/bin/python src/scripts/probe_venues.py --urls <events-url>
   ```

   Or render it from a Python shell in `src/`:

   ```python
   from scrapers.headless import render_html
   html = render_html("https://example.org/events")
   ```

3. **Fix the config first.** New selectors, a different fetcher type, a
   `fallback`. Change code only if the platform needs a new fetcher.
4. **Redeploy** with `make deploy ENV=dev` and confirm `ok`.

A big drop in a source's event count with status `ok` is worth a look too. It
can mean a selector now matches only part of the list, or a season ended.

## The `/curate` routine

`.claude/skills/curate/SKILL.md` is a Claude Code skill that runs the whole
maintenance pass on dev. Run `/curate` in a Claude Code session at the repo
root. Phases:

1. Snapshot per-community event counts, deploy dev, read the refresh report,
   fix real parser breaks.
2. Compare counts against the snapshot and investigate sharp drops.
3. `make verify-rules` for recurring-rule drift.
4. Audits: `make check-dupes`, the `calendar-dupe-check` skill, the review
   queue, and `make check-links`.
5. Growth: `make discover-dry`, wire real fetchers for good finds, and re-probe
   known `manual` venues for a newly published calendar.
6. Map pins: list every unpinned event, recover locations with `venue` or
   `location_overrides`, geocode.
7. Final deploy, scoped commits, and an offer to promote. It never promotes on
   its own.

You can do every step by hand with the targets below. The skill is a checklist
with judgment attached.

### The nightly unattended version

`make curate-job` (`src/curate_job.py`, the `astoria-calendar-curate` timer at
01:30) runs the same routine without a person. It is optional. The runner first
runs discovery against dev, then starts a headless Claude Code agent that
follows the curate skill. The agent works on dev only and may edit five data
files under `data/dev/`, never code. It also rules on the entries the dupe job
parked in `dupe_review_queue.json`.

The runner does not trust the agent. After it finishes, the runner checks that
only the allowed files changed, runs the full test suite, confirms no new
duplicate clusters appeared, bounds the drop in event count, and checks that no
source the agent reconfigured went from working to broken. If every gate
passes it promotes dev to prod, checks prod the same way and commits, with the
agent's summary as the commit body. If any gate fails it resets to the starting
commit and redeploys both environments.

Anything the agent could not fix within its limits, such as a parser that needs
a code change, is listed under NEEDS A HUMAN in that commit body. Read it with
`git log --grep "nightly curate"`. The transcript is in
`dist/dev/data/curate_job.log`. `make curate-job-dry` prints what it would do.

## Discovery

```bash
make discover-dry ENV=dev    # print candidates, write nothing
make discover ENV=dev        # add candidates, then deploy dev
```

`src/discover.py` sends `src/prompts/discover.md` and the list of tracked
communities to the Claude CLI. The call is least-privilege: `--tools` limits
the model to `WebSearch` and `WebFetch` only (no `Bash`/`Edit`/`Write` it could
be talked into misusing), `--strict-mcp-config` drops MCP servers, and there is
no `acceptEdits` — its JSON answer is parsed and written by the script itself,
so it never edits a file directly. New finds are added to `data/dev/sources.json`
as `manual` and `unverified`, and the run is logged to `data/dev/candidates.json`.
The finds are committed automatically.

Discovery only proposes. Review each find: delete what is wrong, fix the
category, and wire a real fetcher where the site has one. A weekly timer runs
discovery on dev only.

## Verify recurring rules

```bash
make verify-rules ENV=dev
```

For each recurring rule in `manual_events`, fetches the venue page and looks
for the activity (trivia, bingo, run, and so on) and the rule's weekday.
Results go to `rule_report.json`:

| Result | Meaning | Action |
|---|---|---|
| `confirmed` | Page mentions the activity and the weekday near it | None |
| `review` | Reachable, not corroborated in static HTML | If the detail names a different weekday, the venue probably moved the night. Update `byday`. If the page is JS-rendered, check it in a browser. |
| `unreachable` | Social-only, dead, or fetch error | Leave it, or remove it if the venue is gone |

It never edits rules.

## Check for duplicates

```bash
make check-dupes ENV=dev     # deterministic, no LLM
make dupe-scan ENV=dev       # LLM, read-only
```

Each flagged cluster is a judgment call. See
[deduplication.md](deduplication.md) for how to fix one with a rule or a
supersede.

If the daily dupe job is enabled, check `data/dev/dupe_review_queue.json` from
time to time. It holds groups the job was not confident about. Fix, promote or
dismiss each one, and remove it from the queue.

## Check links

```bash
make check-links ENV=dev
```

For every event in the next 7 days, fetches its `url` and checks that the page
shows the event. Results go to `link_report.json`:

| Verdict | Meaning |
|---|---|
| `ok` | Title words found on the page |
| `date-only` | Title not found, date found |
| `bare-domain` | Link is a site root. Usually means the source has no per-event links. |
| `unconfirmed` | Reachable, but neither title nor date is in the static HTML (often JS-rendered) |
| `dead` | 404, DNS failure, or malformed URL. A real bug. |
| `blocked` | 403, 429 or timeout. The site declined a bot. |
| `social` | Instagram or Facebook, login-walled |

It prints a deduplicated list of `dead`, `bare-domain` and `unconfirmed` links.
Open each one, confirm it shows the right event on the right date, and fix the
source: repoint the link, drop a dead event, or switch to a fetcher that yields
per-event links. `blocked` and `social` are informational.

## Geocoding

An event appears on the map only if its `location` geocodes to a point inside
the neighborhood bounding box (`BBOX` in `src/scrapers/geocode.py`).

**How it runs.** Each refresh geocodes locations not already in
`data/<env>/venues.json` and commits the cache. A miss is cached with a date and
retried after 14 days. Events are then stamped from the cache with no network
calls.

**How a location is resolved.** `geocode.py` tries several query variants in
order: the street address alone, the venue name, the full string, the contents
of a parenthetical, then a known parent place (for example "Astoria Pool" falls
back to Astoria Park). The first result inside the bounding box wins. With
Google, results that are only a neighborhood or locality centroid are rejected,
so an unknown name produces no pin rather than a wrong one.

**Finding unpinned events:**

```bash
.venv/bin/python -c "import json; d=json.load(open('dist/dev/data/communities.json')); \
m=[e for e in d['events'] if not e.get('lat')]; print(len(m),'unpinned'); \
[print(' ',e.get('community'),'|',e.get('location') or '(none)','|',e.get('title')) for e in m]"
```

For each one, find where it actually happens:

- **One venue for the whole community:** add `venue` to the community.
- **Venue varies by event:** add a `location_overrides` entry matched on
  `community` and `title_contains` or `url_contains`.
- **Online, no fixed place, or out of area:** leave it unpinned. It appears in
  the map's "Online & elsewhere" list.

Use a street address. Then:

```bash
make deploy ENV=dev          # apply the new locations (and geocode them)
make geocode ENV=dev         # optional: re-run geocoding by hand
```

`make geocode ENV=dev FORCE=1` re-geocodes every cached location except entries
marked `"verified": true`. Use it after switching geocoder backends. To fix a
wrong pin by hand, edit its entry in `venues.json` and set `"verified": true`.

## Regular checks

| How often | What |
|---|---|
| After any source change | `make refresh-report`, `make check-dupes` |
| Weekly | `/curate`, or at least the refresh report, `verify-rules` and `check-links` |
| When the dupe job reports down | Read `dist/dev/data/dupes_job.log`. A dirty-tree abort means something tracked was left uncommitted. |
| Occasionally | Drain `dupe_review_queue.json`; push the repo to its remote |
