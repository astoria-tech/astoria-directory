# calendar-dupe-check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an LLM pass that finds calendar duplicates the deterministic dedupe misses, plus a test-guarded loop that feeds each confirmed dupe back into the deterministic checker (rule preferred, manual override fallback) until the calendar is clean.

**Architecture:** A read-only LLM *finder* (`src/dupescan.py`, modeled exactly on `src/discover.py`) reports confirmed dupe groups from the deployed calendar. An orchestrating skill (`.claude/skills/calendar-dupe-check/`) turns each finding into a durable fix: it prefers loosening/adding a `normalize.py` rule (gated by the `test_dedupe.py` regression suite), and falls back to a new `dupe_overrides` mechanism in `sources.json` for one-offs. Confident fixes are pushed to prod automatically; borderline ones are parked in a review queue for the next `curate` pass.

**Tech Stack:** Python 3.13 (stdlib only), the local `claude` CLI (headless `-p`), Make-driven env threading, plain-script regression tests.

## Global Constraints

- **No new pip dependencies.** Stdlib only, matching `discover.py`.
- **CLI flag style:** mirror `discover.py` — flags parsed via `in sys.argv` membership, NOT argparse.
- **ENV is never parsed in Python.** Scripts import paths from `scrapers.paths`; the Makefile `$(TOOL)` recipe sets `ASTORIA_BASE`/`ASTORIA_DATA` per ENV. Mirror `check_dupes.py`.
- **Every deterministic change gets a `test_dedupe.py` case**, and no existing safety (no-over-merge) case may break.
- **Test runner:** `test_dedupe.py` / `test_dupescan.py` are plain top-level `check(name, cond)` scripts (no pytest), run with `.venv/bin/python src/scripts/<file>.py`.
- **Prod reachability:** prod runs the *copied* code+data in `dist/prod/` (refresh timer every 3h, CWD `dist/prod`). A `normalize.py`/`refresh.py` change reaches prod ONLY via `make deploy ENV=prod` (which `rsync --delete`s `src/scrapers/` → `dist/prod/scrapers/`). A `dupe_overrides` change in `data/dev/sources.json` reaches prod via `make promote-sources` then `make deploy ENV=prod`. `dist/` is gitignored; committing alone changes nothing live.
- **Override identity key:** `{date, source_url}` — the durable identity across re-scrapes.

---

### Task 1: `apply_dupe_overrides` deterministic pass

**Files:**
- Modify: `src/scrapers/normalize.py` (add function near the other dedupe passes, ~after `dedupe` at L372)
- Test: `src/scripts/test_dedupe.py` (append cases + import)

**Interfaces:**
- Produces: `apply_dupe_overrides(events, overrides, report=None) -> list` — drops events per `dupe_overrides` config. `overrides` is a list of dicts, each either `{"suppress": {"date","source_url"}, "reason"}` or `{"merge": [{"date","source_url"}, ...], "keep": {"date","source_url"}, "reason"}`. Appends `{"method","dropped","kept"}` entries to `report`. Stale (no-match) selectors are logged and skipped.

- [ ] **Step 1: Write the failing tests** — append to `src/scripts/test_dedupe.py`:

```python
# --- dupe_overrides (manual one-off fallback) ---
from scrapers.normalize import apply_dupe_overrides  # noqa: E402

def evu(title, community, date, source_url, time=None):
    return {"title": title, "community": community, "date": date,
            "time": time, "source_url": source_url}

# merge: keep the authoritative-url copy, drop the other
_merge_events = [
    evu("Open Mic", "Venue A", "2026-08-01", "https://venuea.com/e/1"),
    evu("Open Mic Night", "AstoriaEvents Aggregator", "2026-08-01", "https://agg.com/p/9"),
]
_merge_ov = [{"merge": [{"date": "2026-08-01", "source_url": "https://venuea.com/e/1"},
                        {"date": "2026-08-01", "source_url": "https://agg.com/p/9"}],
              "keep": {"date": "2026-08-01", "source_url": "https://venuea.com/e/1"},
              "reason": "same open mic, aggregator re-post"}]
_merged = apply_dupe_overrides(_merge_events, _merge_ov)
check("dupe_override merge collapses to 1", len(_merged) == 1)
check("dupe_override merge keeps authoritative url",
      _merged[0]["source_url"] == "https://venuea.com/e/1")

# suppress: drop exactly the selected event
_supp_events = [
    evu("Farmers Market", "Aggregator", "2026-08-02", "https://agg.com/p/22"),
    evu("Farmers Market", "Local Farm", "2026-08-02", "https://farm.com/e/3"),
]
_supp_ov = [{"suppress": {"date": "2026-08-02", "source_url": "https://agg.com/p/22"},
             "reason": "aggregator dup of the farm's own listing"}]
_supp = apply_dupe_overrides(_supp_events, _supp_ov)
check("dupe_override suppress drops 1", len(_supp) == 1)
check("dupe_override suppress keeps the right one",
      _supp[0]["source_url"] == "https://farm.com/e/3")

# stale selector: nothing matches -> events untouched, logged in report
_stale_report = []
_stale = apply_dupe_overrides(_supp_events,
    [{"suppress": {"date": "2026-08-02", "source_url": "https://nope.com/x"}, "reason": "stale"}],
    _stale_report)
check("dupe_override stale keeps all events", len(_stale) == 2)
check("dupe_override stale is logged",
      any("stale" in r["method"] for r in _stale_report))

# does NOT touch unrelated same-date events
_unrelated = apply_dupe_overrides(
    _supp_events + [evu("Chess Club", "Library", "2026-08-02", "https://lib.com/e/5")],
    _supp_ov)
check("dupe_override leaves unrelated events", len(_unrelated) == 2 and
      any(e["title"] == "Chess Club" for e in _unrelated))
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python src/scripts/test_dedupe.py`
Expected: FAIL — `ImportError: cannot import name 'apply_dupe_overrides'`.

- [ ] **Step 3: Implement the pass** — add to `src/scrapers/normalize.py` after `dedupe` (~L372):

```python
def apply_dupe_overrides(events, overrides, report=None):
    """Apply manual dupe_overrides from sources.json — the fallback for one-off
    duplicates no safe general rule can catch. Each selector is the durable
    {date, source_url} identity of an event.

    Forms:
      {"suppress": {"date","source_url"}, "reason": ...}
        -> drop the single matching event.
      {"merge": [{"date","source_url"}, ...], "keep": {"date","source_url"}, "reason": ...}
        -> keep the event matching "keep"; drop the other listed members.
    Selectors that match nothing (stale overrides) are logged and skipped.
    """
    def matches(e, sel):
        return (e.get("date") == sel.get("date")
                and e.get("source_url") == sel.get("source_url"))

    suppress_sels, merge_rules = [], []
    for ov in overrides or []:
        if "suppress" in ov:
            if any(matches(e, ov["suppress"]) for e in events):
                suppress_sels.append(ov["suppress"])
            elif report is not None:
                report.append({"method": f"dupe_override suppress stale (no match): {ov.get('reason', '')}",
                               "dropped": ov["suppress"], "kept": None})
        elif "merge" in ov:
            members = [e for e in events if any(matches(e, s) for s in ov["merge"])]
            keeper = next((e for e in events if matches(e, ov.get("keep", {}))), None)
            if keeper is not None and len(members) >= 2:
                merge_rules.append((ov["merge"], ov["keep"], ov.get("reason", "")))
            elif report is not None:
                report.append({"method": f"dupe_override merge stale/incomplete: {ov.get('reason', '')}",
                               "dropped": ov, "kept": None})

    out = []
    for e in events:
        dropped = False
        for sel in suppress_sels:
            if matches(e, sel):
                if report is not None:
                    report.append({"method": "dupe_override suppress", "dropped": e, "kept": None})
                dropped = True
                break
        if dropped:
            continue
        for member_sels, keep_sel, reason in merge_rules:
            if matches(e, keep_sel):
                break  # the keeper — keep it
            if any(matches(e, s) for s in member_sels):
                keeper = next((x for x in events if matches(x, keep_sel)), None)
                if report is not None:
                    report.append({"method": f"dupe_override merge: {reason}", "dropped": e, "kept": keeper})
                dropped = True
                break
        if not dropped:
            out.append(e)
    return out
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv/bin/python src/scripts/test_dedupe.py`
Expected: PASS — all new `dupe_override ...` checks print `  ok  `, and every pre-existing check still passes.

- [ ] **Step 5: Commit**

```bash
git add src/scrapers/normalize.py src/scripts/test_dedupe.py
git commit -m "dedupe: add apply_dupe_overrides one-off merge/suppress pass"
```

---

### Task 2: Wire `dupe_overrides` into the refresh pipeline

**Files:**
- Modify: `src/refresh.py` (import block L32–35; pipeline L405–407)

**Interfaces:**
- Consumes: `apply_dupe_overrides` (Task 1); `reg` (the loaded `sources.json` dict, `main()` L318).
- Produces: the pipeline now honors a top-level `dupe_overrides` list in `sources.json`, applied before all token/venue passes.

- [ ] **Step 1: Add the import** — in `src/refresh.py`, extend the `from scrapers.normalize import (...)` block (L32–35) to include `apply_dupe_overrides`.

- [ ] **Step 2: Apply overrides first in the pipeline** — in `src/refresh.py` `main()`, change the dedupe entry (L405–407) from:

```python
    dedup_report = []  # audit of every merge: {method, dropped, kept}
    dated, recurring = [], []
    for ev in dedupe(manual + scraped, dedup_report):
```

to:

```python
    dedup_report = []  # audit of every merge: {method, dropped, kept}
    overridden = apply_dupe_overrides(manual + scraped, reg.get("dupe_overrides", []), dedup_report)
    dated, recurring = [], []
    for ev in dedupe(overridden, dedup_report):
```

- [ ] **Step 3: Verify end-to-end on dev with a temporary override.** Pick a real upcoming event to target:

```bash
.venv/bin/python -c "import json; d=json.load(open('dist/dev/data/communities.json')); \
e=[x for x in d['events'] if x.get('date')][0]; print(e['date'], e['source_url'], '::', e['title'])"
```

Add a temporary suppress override for that exact `{date, source_url}` to `data/dev/sources.json` (top-level key):

```json
"dupe_overrides": [
  {"suppress": {"date": "<date-from-above>", "source_url": "<source_url-from-above>"}, "reason": "TEMP verify"}
]
```

- [ ] **Step 4: Deploy dev and confirm the event was dropped via the override.**

Run:
```bash
make deploy ENV=dev
.venv/bin/python -c "import json; r=json.load(open('dist/dev/data/dedupe_report.json')); \
print([x['method'] for x in r if 'dupe_override' in x['method']])"
```
Expected: the printed list contains `'dupe_override suppress'` (the targeted event was removed).

- [ ] **Step 5: Revert the temporary override** — remove the `dupe_overrides` block from `data/dev/sources.json`, re-run `make deploy ENV=dev` to restore the event.

- [ ] **Step 6: Commit** (code only; the temp data edit was reverted):

```bash
git add src/refresh.py
git commit -m "refresh: honor dupe_overrides before the dedupe passes"
```

---

### Task 3: Finder scaffolding — paths, prompt, and pure helpers

**Files:**
- Modify: `src/scrapers/paths.py` (add constants after `RAW_DUMP`/`SOURCES_BAK`, ~L45)
- Create: `src/scrapers/jsonextract.py` (shared tolerant JSON-array extractor)
- Modify: `src/discover.py` (refactor `parse_candidates` to delegate to the shared extractor)
- Create: `src/prompts/dupes.md`
- Create: `src/dupescan.py` (pure helpers only in this task)
- Test: `src/scripts/test_dupescan.py`

**Interfaces:**
- Produces (paths): `DUPES_PROMPT`, `DUPE_SCAN_REPORT`, `DUPE_SCAN_RAW`, `DUPE_REVIEW_QUEUE`.
- Produces (shared): `extract_json_array(raw) -> list` in `src/scrapers/jsonextract.py` — tolerant JSON-array extraction (code fences / prose preamble / `{"key": [...]}` wrapper), `[]` if no array of objects is found. The one canonical copy, imported by BOTH `discover.py` and `dupescan.py`.
- Produces (dupescan helpers):
  - `load_events() -> list` — reads `COMMUNITIES`'s `["events"]`.
  - `upcoming_multi_event_dates(events, today) -> dict[str, list]` — `date -> events`, only dates `>= today` with `>= 2` events.
  - `iso_week_chunks(by_date) -> list[list[tuple[str, list]]]` — groups `(date, events)` items by ISO (year, week), sorted; each chunk is one week.
  - `build_prompt(chunk) -> str` — `DUPES_PROMPT` template + a JSON block of the chunk's indexed events.
  - `parse_groups(raw) -> list` — thin wrapper: `return extract_json_array(raw)`.
- Changes: `discover.parse_candidates(raw)` keeps its log-on-empty behavior but delegates the scan to `extract_json_array` (no behavior change for discover).

- [ ] **Step 1: Add path constants** — in `src/scrapers/paths.py`, after the `SOURCES_BAK` line (~L45):

```python
DUPES_PROMPT = os.path.join(CODE_ROOT, "prompts", "dupes.md")          # LLM dupe-finder prompt
DUPE_SCAN_REPORT = os.path.join(DATA, "dupe_scan_report.json")         # LLM dupe-finder output
DUPE_SCAN_RAW = os.path.join(DATA, ".dupescan_raw.txt")                # last raw model response
DUPE_REVIEW_QUEUE = os.path.join(DATA, "dupe_review_queue.json")       # deferred low-confidence dupes for curate
```

- [ ] **Step 2: Create the shared JSON extractor** — create `src/scrapers/jsonextract.py` (this is the ONE canonical copy of the tolerant array scanner; move the logic out of `discover.py`):

```python
"""Tolerant extraction of a JSON array from LLM text output — shared by the
discover and dupescan finders. Handles code fences, a prose preamble, and a
{"key": [...]} wrapper; returns [] when no JSON array of objects is found."""
import json
import re


def extract_json_array(raw):
    text = re.sub(r"```(?:json)?", "", raw).strip()
    try:
        val = json.loads(text)
        if isinstance(val, list):
            return val
        if isinstance(val, dict):
            for v in val.values():
                if isinstance(v, list):
                    return v
    except json.JSONDecodeError:
        pass
    for start in (i for i, ch in enumerate(text) if ch == "["):
        depth = 0
        for end in range(start, len(text)):
            if text[end] == "[":
                depth += 1
            elif text[end] == "]":
                depth -= 1
                if depth == 0:
                    try:
                        val = json.loads(text[start:end + 1])
                    except json.JSONDecodeError:
                        break
                    if isinstance(val, list) and (not val or isinstance(val[0], dict)):
                        return val
                    break
    return []
```

- [ ] **Step 3: Refactor `discover.py` to use the shared extractor.** In `src/discover.py`: (a) add `from scrapers.jsonextract import extract_json_array` to the imports; (b) replace the BODY of `parse_candidates(raw)` (keep the existing docstring and the log-on-empty behavior) with:

```python
def parse_candidates(raw):
    """... keep the existing docstring verbatim ..."""
    found = extract_json_array(raw)
    if not found:
        log(f"no JSON array found in model output (saved to {RAW_DUMP})")
    return found
```

Delete the now-dead inline scanner logic from `parse_candidates`. Do not change any other function.

- [ ] **Step 4: Write the finder prompt** — create `src/prompts/dupes.md`:

```markdown
You are auditing a community events calendar for DUPLICATE listings — the same
real-world event listed more than once. Below is a set of events grouped by date,
each with an index. Identify groups of events that are the SAME real-world event.

An event is a duplicate of another when it is the same happening: same organizer
or venue, same date, same actual event — even if the title wording, the listing
venue, or the source differ. Common cases:
- a subtitle/wording variant of the same event ("Trivia" vs "Trivia Night | Prizes!")
- an event listed by both the host group AND the venue it happens at
- an aggregator re-posting an event that the venue itself also posted

Be CONSERVATIVE. Do NOT group events that merely share a category or activity:
- Different instances of a recurring series are NOT duplicates.
- Similar-but-distinct events are NOT duplicates. Example: "Kids Art Class" and
  "Kids Music Class" at the same venue are DIFFERENT events, not duplicates.
- If two events might just be different things that sound alike, do NOT group them.

Return ONLY a JSON array. Each element is one duplicate group:
[
  {
    "members": [<indexes of the duplicate events>],
    "keep": <index of the member with the most authoritative/complete listing>,
    "generalizable": <true if a general title/venue rule could catch this class of
                      dup; false if it's a one-off only a manual override can fix>,
    "reason": "<one sentence: why these are the same real-world event>"
  }
]
If there are no duplicates, return [].

EVENTS:
```

- [ ] **Step 5: Write the failing helper tests** — create `src/scripts/test_dupescan.py` (the `parse_groups` cases transitively exercise the shared `extract_json_array`):

```python
"""Regression tests for the dupe-finder helpers (dupescan.py).
Run: .venv/bin/python src/scripts/test_dupescan.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dupescan import (iso_week_chunks, parse_groups,  # noqa: E402
                      upcoming_multi_event_dates)


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


def e(date, title="X"):
    return {"date": date, "title": title, "community": "C",
            "time": None, "url": "u", "source_url": "s"}


# only future dates with >= 2 events survive
_events = [e("2026-08-01"), e("2026-08-01"), e("2026-08-02"),
           e("2020-01-01"), e("2020-01-01")]
_multi = upcoming_multi_event_dates(_events, "2026-07-26")
check("keeps future multi-event date", "2026-08-01" in _multi)
check("drops future single-event date", "2026-08-02" not in _multi)
check("drops past dates", "2020-01-01" not in _multi)

# ISO-week chunking groups same-week dates, splits across weeks
_chunks = iso_week_chunks({"2026-08-03": [e("2026-08-03")],      # Mon, wk 32
                           "2026-08-04": [e("2026-08-04")],      # Tue, wk 32
                           "2026-08-10": [e("2026-08-10")]})     # Mon, wk 33
check("two ISO weeks -> two chunks", len(_chunks) == 2)
check("same-week dates share a chunk",
      any(len(c) == 2 for c in _chunks) and any(len(c) == 1 for c in _chunks))

# tolerant JSON extraction
check("parses fenced JSON array",
      parse_groups('```json\n[{"members":[0,1]}]\n```') == [{"members": [0, 1]}])
check("parses array after prose",
      parse_groups('Sure! Here:\n[{"members":[2,3]}]') == [{"members": [2, 3]}])
check("garbage -> empty list", parse_groups("no json here") == [])

print("all dupescan tests passed")
```

- [ ] **Step 6: Run to verify it fails**

Run: `.venv/bin/python src/scripts/test_dupescan.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'dupescan'` (or missing names).

- [ ] **Step 7: Implement the helpers** — create `src/dupescan.py`:

```python
"""LLM dupe finder — reports duplicate calendar events the deterministic dedupe
missed. Read-only: it writes a report, never mutates sources or the calendar.
Modeled on discover.py. Run via `make dupe-scan ENV=<env>` (needs a deployed dist).
"""
import datetime
import json
import os
import shutil
import subprocess
import sys

from scrapers.jsonextract import extract_json_array
from scrapers.paths import (COMMUNITIES, DUPE_SCAN_RAW, DUPE_SCAN_REPORT,
                            DUPES_PROMPT, ensure_data_dir)

FIELDS = ("title", "community", "time", "url", "source_url")


def load_events():
    if not os.path.exists(COMMUNITIES):
        sys.exit(f"no communities.json at {COMMUNITIES} — run `make deploy ENV=<env>` first")
    return json.load(open(COMMUNITIES, encoding="utf-8"))["events"]


def upcoming_multi_event_dates(events, today):
    """date -> [events], keeping only dates >= today that have >= 2 events."""
    by_date = {}
    for ev in events:
        d = ev.get("date")
        if d and d >= today:
            by_date.setdefault(d, []).append(ev)
    return {d: evs for d, evs in by_date.items() if len(evs) >= 2}


def iso_week_chunks(by_date):
    """Group (date, events) items into per-ISO-week chunks, chronologically."""
    weeks = {}
    for d in sorted(by_date):
        wk = datetime.date.fromisoformat(d).isocalendar()[:2]
        weeks.setdefault(wk, []).append((d, by_date[d]))
    return [weeks[wk] for wk in sorted(weeks)]


def build_prompt(chunk):
    """Prompt template + an indexed JSON block of every event in the chunk."""
    rows, idx = [], 0
    for date, evs in chunk:
        for ev in evs:
            rows.append({"i": idx, "date": date, **{f: ev.get(f) for f in FIELDS}})
            idx += 1
    return open(DUPES_PROMPT, encoding="utf-8").read() + \
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n"


def parse_groups(raw):
    """Pull the JSON array of dup groups out of the model's text. [] if none."""
    return extract_json_array(raw)
```

- [ ] **Step 8: Run to verify it passes**

Run: `.venv/bin/python src/scripts/test_dupescan.py`
Expected: PASS — ends with `all dupescan tests passed`.

- [ ] **Step 9: Regression-check the discover.py refactor** (its parse path now goes through the shared helper). Seed a fake raw response and confirm discover still parses it:

```bash
mkdir -p dist/dev/data
printf '```json\n[{"name":"X","url":"https://x.com","category":"arts"}]\n```' > dist/dev/data/.discover_raw.txt
ASTORIA_BASE=$(pwd)/data/dev ASTORIA_DATA=$(pwd)/dist/dev/data .venv/bin/python src/discover.py --from-raw --dry-run
```
Expected: prints the candidate JSON array (parse via the shared extractor works); no crash, no write.

- [ ] **Step 10: Commit**

```bash
git add src/scrapers/paths.py src/scrapers/jsonextract.py src/discover.py src/prompts/dupes.md src/dupescan.py src/scripts/test_dupescan.py
git commit -m "dupescan: finder scaffolding + shared JSON extractor (discover reuses it)"
```

---

### Task 4: Finder CLI — claude glue, report writing, Make targets

**Files:**
- Modify: `src/dupescan.py` (add claude invocation + `main()`)
- Modify: `Makefile` (add `dupe-scan`, `dupe-scan-dry`, `test-dedupe`, `test-dupescan`)

**Interfaces:**
- Consumes: helpers from Task 3.
- Produces: `resolve_claude()`, `run_claude(prompt)`, `main()`. `make dupe-scan ENV=<env>` writes `DUPE_SCAN_REPORT` = `{"ran_at", "scanned", "groups": [...]}`. Each group also carries a `date` and resolved `members` (full event dicts, not just indexes). `--dry-run` prints and writes nothing; `--from-raw` reparses `DUPE_SCAN_RAW` (offline smoke).

- [ ] **Step 1: Add claude glue + main** — append to `src/dupescan.py`:

```python
def resolve_claude():
    path = shutil.which("claude")
    if path:
        return path
    fallback = os.path.expanduser("~/.local/bin/claude")
    if os.path.exists(fallback):
        return fallback
    sys.exit("error: 'claude' CLI not found (PATH or ~/.local/bin)")


def run_claude(prompt):
    claude = resolve_claude()
    proc = subprocess.run(
        [claude, "-p", prompt, "--output-format", "text"],
        capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        sys.exit(f"claude failed (rc={proc.returncode}): {proc.stderr.strip()[:200]}")
    with open(DUPE_SCAN_RAW, "w", encoding="utf-8") as fh:
        fh.write(proc.stdout)
    return proc.stdout


def _resolve_group(group, indexed):
    """Turn a model group (member indexes) into a report entry with full events."""
    members = [indexed[i] for i in group.get("members", []) if i in indexed]
    if len(members) < 2:
        return None
    keep = group.get("keep")
    return {
        "date": members[0].get("date"),
        "members": [{k: m.get(k) for k in ("date", *FIELDS)} for m in members],
        "keep": keep if keep in group.get("members", []) else group.get("members", [None])[0],
        "generalizable": bool(group.get("generalizable")),
        "reason": group.get("reason", ""),
    }


def main():
    dry = "--dry-run" in sys.argv
    from_raw = "--from-raw" in sys.argv
    events = load_events()

    if from_raw:                       # offline: reparse the last saved response
        groups = parse_groups(open(DUPE_SCAN_RAW, encoding="utf-8").read())
        found = [g for g in groups if isinstance(g, dict)]
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0

    by_date = upcoming_multi_event_dates(events, datetime.date.today().isoformat())
    chunks = iso_week_chunks(by_date)
    found = []
    for chunk in chunks:
        indexed, idx = {}, 0
        for date, evs in chunk:
            for ev in evs:
                indexed[idx] = {"date": date, **ev}
                idx += 1
        raw = run_claude(build_prompt(chunk))
        for g in parse_groups(raw):
            if isinstance(g, dict):
                entry = _resolve_group(g, indexed)
                if entry:
                    found.append(entry)

    print(f"found {len(found)} duplicate group(s) across {len(events)} events")
    if dry:
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0

    ensure_data_dir()
    json.dump({"ran_at": datetime.datetime.now().isoformat(timespec="seconds"),
               "scanned": len(events), "groups": found},
              open(DUPE_SCAN_REPORT, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print(f"wrote {DUPE_SCAN_REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: Add Make targets** — in `Makefile`, after the `check-dupes` target (~L96):

```makefile
dupe-scan: ## LLM-find residual duplicate events in the deployed calendar (read-only)
	$(TOOL) src/dupescan.py

dupe-scan-dry: ## Print dupe finds, write nothing
	$(TOOL) src/dupescan.py --dry-run

test-dedupe: ## Run the deterministic dedupe regression suite
	$(PY) src/scripts/test_dedupe.py

test-dupescan: ## Run the dupe-finder helper tests
	$(PY) src/scripts/test_dupescan.py
```

- [ ] **Step 3: Offline smoke test of the CLI** — seed a fake raw response and reparse it (no claude call, no writes):

```bash
mkdir -p dist/dev/data
printf '```json\n[{"members":[0,1],"keep":0,"generalizable":true,"reason":"same event"}]\n```' > dist/dev/data/.dupescan_raw.txt
ASTORIA_BASE=$(pwd)/data/dev ASTORIA_DATA=$(pwd)/dist/dev/data .venv/bin/python src/dupescan.py --from-raw
```
Expected: prints a JSON array containing the one group `{"members":[0,1],...}`.

- [ ] **Step 4: Live smoke test (requires deployed dev + authenticated `claude`).**

Run:
```bash
make deploy ENV=dev
make dupe-scan-dry ENV=dev
```
Expected: prints `found N duplicate group(s) across M events` and a JSON list (possibly empty). No file written (dry). Confirms chunking + claude + parse end-to-end.

- [ ] **Step 5: Verify the regression suites still pass**

Run: `make test-dedupe && make test-dupescan`
Expected: both PASS.

- [ ] **Step 6: Commit**

```bash
git add src/dupescan.py Makefile
git commit -m "dupescan: claude glue, report writer, make targets"
```

---

### Task 5: The `calendar-dupe-check` skill (the loop)

**Files:**
- Create: `.claude/skills/calendar-dupe-check/SKILL.md`

**Interfaces:**
- Consumes: `make dupe-scan`, `make check-dupes`, `make test-dedupe`, `make deploy`, `make promote-sources`; `dupe_overrides` in `sources.json`; `DUPE_SCAN_REPORT`; `DUPE_REVIEW_QUEUE`.
- Produces: the operator runbook. No code.

- [ ] **Step 1: Write the skill** — create `.claude/skills/calendar-dupe-check/SKILL.md`:

````markdown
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
   - Edit a pass or tunable in `src/scrapers/normalize.py` to catch the pattern
     (see the eight passes; adjust the closest one, e.g. `dedupe_fuzzy`,
     `dedupe_primary`, or a tunable like `MIN_SHARED`).
   - Run `make test-dedupe`. If it passes AND merges only the intended dup(s):
     **add a regression case** to `src/scripts/test_dedupe.py` for the new
     pattern (a merge case) AND a matching no-over-merge safety case, then
     re-run `make test-dedupe`.
   - If it trips ANY existing safety case, or would over-merge distinct events:
     **revert the rule change** and use an override instead.
   - **Override fallback (one-offs):** add a `dupe_overrides` entry to
     `data/dev/sources.json` keyed on `{date, source_url}` (see forms below).
4. **Re-verify:** `make deploy ENV=dev` → `make dupe-scan ENV=dev` →
   `make check-dupes ENV=dev`. Repeat from step 3 until no confident dupes
   remain.

## Confidence gate (what reaches prod)

For each resolution, classify:

- **Confident → push to prod now:**
  - a rule change with the FULL `make test-dedupe` suite green (incl. every
    no-over-merge safety case) and the re-scan showing the target gone with no
    unexpected drop in total event count; **or**
  - an override whose members are unmistakably the same event and whose keep
    pick is obvious.
  - Action:
    - rule fix: `git commit` the normalize.py + test_dedupe.py change, then
      `make deploy ENV=prod` (this rsyncs src → dist/prod and refreshes).
    - override: `make promote-sources` then `make deploy ENV=prod`.
- **Not confident → defer to curate:**
  - a rule reverted for over-merge risk AND an ambiguous override (unclear the
    two are the same, or unclear which to keep), or the finder's `reason` is weak.
  - Action: leave it in dev only (no prod deploy) and append the group to
    `data/dev/dupe_review_queue.json` as:
    ```json
    {"date": "...", "members": [{"title","community","time","url","source_url"}],
     "reason": "why it's a suspected dup", "why_deferred": "why it wasn't auto-fixed",
     "deferred_on": "YYYY-MM-DD"}
    ```
    (create the file as a JSON list if absent; append otherwise).

## dupe_overrides forms (in sources.json)

```json
"dupe_overrides": [
  {"suppress": {"date": "2026-08-02", "source_url": "https://agg.com/p/22"},
   "reason": "aggregator dup of the venue's own listing"},
  {"merge": [{"date": "2026-08-01", "source_url": "https://venuea.com/e/1"},
             {"date": "2026-08-01", "source_url": "https://agg.com/p/9"}],
   "keep": {"date": "2026-08-01", "source_url": "https://venuea.com/e/1"},
   "reason": "same open mic, aggregator re-post"}
]
```

## Finish

Summarize: rules touched (+ regression cases added), overrides added (+ which
env), what was deployed to prod, and what was deferred to the review queue.
Never push a fix to prod that isn't `test-dedupe`-green.
````

- [ ] **Step 2: Verify the skill is discoverable and internally consistent** — confirm the frontmatter parses and the commands match the real Make targets:

```bash
head -3 .claude/skills/calendar-dupe-check/SKILL.md
grep -E 'make (dupe-scan|check-dupes|test-dedupe|deploy|promote-sources)' .claude/skills/calendar-dupe-check/SKILL.md
```
Expected: frontmatter `name:`/`description:` present; every referenced target exists in the Makefile (cross-check `grep -E '^(dupe-scan|check-dupes|test-dedupe|deploy|promote-sources):' Makefile`).

- [ ] **Step 3: Commit**

```bash
git add .claude/skills/calendar-dupe-check/SKILL.md
git commit -m "skill: calendar-dupe-check loop (find, fix, gate, defer)"
```

---

### Task 6: Wire the loop into the curate skill

**Files:**
- Modify: `.claude/skills/curate/SKILL.md` (Phase 4, after the `check-dupes` step)

**Interfaces:**
- Consumes: the `calendar-dupe-check` skill (Task 5); `data/dev/dupe_review_queue.json`.
- Produces: curate Phase 4 now runs the LLM dupe loop and drains the review queue.

- [ ] **Step 1: Locate the anchor** — find the `check-dupes` step in Phase 4:

```bash
grep -n "check-dupes" .claude/skills/curate/SKILL.md
```
Expected: one hit inside Phase 4 (the residual-duplicate audit step).

- [ ] **Step 2: Insert the LLM dupe step** — immediately AFTER the `make check-dupes ENV=dev` step in Phase 4, add:

```markdown
   Then run the **LLM dupe pass**: invoke the `calendar-dupe-check` skill. It
   finds duplicates the deterministic passes missed and closes the loop
   (improve the rule, or add a `dupe_overrides` fallback), pushing only
   test-guarded, confident fixes. **Drain the review queue:** read
   `data/dev/dupe_review_queue.json` and present each deferred group as a human
   judgement call — promote to prod (via `make promote-sources` + `make deploy
   ENV=prod`), adjust, or dismiss (removing it from the queue).
```

- [ ] **Step 3: Verify** — confirm the insertion landed in Phase 4 and references the skill:

```bash
grep -n -A6 "check-dupes" .claude/skills/curate/SKILL.md
```
Expected: the new text about invoking `calendar-dupe-check` and draining the queue appears right after the check-dupes step.

- [ ] **Step 4: Commit**

```bash
git add .claude/skills/curate/SKILL.md
git commit -m "curate: run the LLM dupe loop + drain review queue in Phase 4"
```

---

## Self-Review

**Spec coverage:**
- LLM finder, independent same-date scan, week-chunked → Tasks 3–4 (`dupescan.py`, `upcoming_multi_event_dates`, `iso_week_chunks`). ✓
- Prompt with conservative guards → Task 3 (`dupes.md`). ✓
- Prefer-rule / override-fallback resolution → Task 5 loop + Task 1 (`apply_dupe_overrides`). ✓
- Override mechanism keyed on `{date, source_url}`, applied early, logged when stale → Tasks 1–2. ✓
- Test-guarded, re-scan-to-clean loop → Task 5. ✓
- Confidence gate; confident → prod, not-confident → dev + review queue → Task 5. ✓
- Curate Phase 4 integration + queue drain → Task 6. ✓
- Prod reachability facts (deploy rsyncs src→dist) → Global Constraints + Task 5 actions. ✓
- Regression case per deterministic change → Global Constraints + Task 5 step 3. ✓

**Placeholder scan:** none — every step has concrete code/commands. The temp-override values in Task 2 are intentionally derived at runtime from real dev data (steps show the exact commands).

**Type consistency:** `apply_dupe_overrides(events, overrides, report=None)` used identically in Task 1 (def/tests) and Task 2 (call). Finder helper names (`load_events`, `upcoming_multi_event_dates`, `iso_week_chunks`, `build_prompt`, `parse_groups`, `resolve_claude`, `run_claude`, `_resolve_group`, `main`) consistent across Tasks 3–4 and `test_dupescan.py`. Report entry shape `{"method","dropped","kept"}` matches the existing pipeline convention. Path constants (`DUPES_PROMPT`, `DUPE_SCAN_REPORT`, `DUPE_SCAN_RAW`, `DUPE_REVIEW_QUEUE`) defined in Task 3, consumed in Tasks 4–6.
