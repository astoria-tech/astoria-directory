#!/usr/bin/env python3
"""Phase 1 — deterministic refresh (no LLM).

Reads the curated registry (sources.json), scrapes each source with its declared
fetcher, and emits the served artifact (data/communities.json, under the dist):

  - each community's `last_activity` is refreshed from its fetcher (curated value
    kept when a source is `manual` or the fetch fails),
  - `events` = curated manual_events + freshly scraped events, deduped and
    windowed to the upcoming ~10 weeks (recurring rules always kept), plus
    already-started events from the last 7 days carried over from the previous
    artifact when their source has delisted them (scrapers/retain.py),
  - the internal `fetch` blocks are stripped from the public file.

Per-source failures are isolated and logged — one dead site never aborts the run
or clobbers good data. Writes atomically with a .bak backup.

Runs inside a built dist (dist/<env>/), with the project venv:

  make refresh ENV=dev                       # what the timers run
  cd dist/dev && ../../.venv/bin/python refresh.py
"""
import copy
import datetime
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as futures_wait
from urllib.parse import urlparse

from scrapers import fetch
from scrapers.geocode import geocode
from scrapers.http import Http
from scrapers.normalize import (
    FetchResult,
    apply_dupe_supersedes,
    cap_series,
    dedupe,
    dedupe_curators,
    dedupe_fuzzy,
    dedupe_presenter_listing,
    dedupe_primary,
    dedupe_same_account,
    dedupe_same_source,
    dedupe_subset,
    dedupe_title_date,
    prefer_primary_over_curator,
    set_venue_aliases,
    split_second_showings,
    suppress_recurring_dups,
    within_window,
)
from scrapers.paths import (
    CALENDAR_ICS,
    CALENDAR_RSS,
    CODE_ROOT,
    COMMUNITIES,
    DEDUPE_REPORT,
    PAGES,
    REDDIT_ROTATION,
    REFRESH_REPORT,
    RUN_LOG,
    SOURCES,
    VENUES,
    WEB,
    ensure_data_dir,
)
from scrapers.retain import merge_retained, retain_started
from scrapers.util import heal_stale_index_lock, repo_relative, run_git

ensure_data_dir()

WINDOW_WEEKS = 10
# Rolling memory of events that already STARTED: sources delist an event the moment
# it begins, so without this a 10 AM event vanished at the 12:15 rebuild. The
# previous served artifact is the memory; see scrapers/retain.py for the rule.
RETAIN_DAYS = 7

# fetchers whose job is to return events; if one of these comes back empty it's a
# parser problem worth surfacing (vs rss/reddit which only yield a freshness
# signal, and manual which is expected to be empty).
EVENT_FETCHER_TYPES = {"jsonld", "ical", "meetup", "squarespace", "aggregator",
                       "nycparks", "framer", "fullcalendar", "socrates", "rendered",
                       "ig-events", "wixevents", "spothopper", "nyccb",
                       "bookmanager", "linkedjsonld", "eventbrite", "queenslibrary", "tribe",
                       "showpass", "airtable", "partiful", "momaps1", "sculpturecenter",
                       "eventcalendarapp", "wixbookings", "sqsproducts", "shopify",
                       "tildastore", "curiousastoria"}
# fetchers that only ever produce a freshness signal (never calendar events), so
# an empty result is expected, not a parser problem.
SIGNAL_ONLY_FETCHER_TYPES = {"rss", "reddit"}

# Concurrency for the fetch loop. Sources are fetched in parallel across DISTINCT
# hosts, but never two-at-once against the same site (per-host lock, below) — we
# spread load, we don't slam anyone. Headless renders each spawn a full Chromium
# (~300MB), so a separate semaphore caps how many run at once on the Pi.
FETCH_WORKERS = 6      # concurrent fetches across distinct hosts
HEADLESS_LIMIT = 2     # concurrent headless Chromium renders (memory bound)
HEADLESS_FETCHER_TYPES = {"socrates", "fullcalendar", "rendered", "wixevents",
                          "queenslibrary", "tildastore", "shopify"}

# Hard wall-clock ceiling for the whole fetch phase. A normal parallel run is
# ~50-70s; this is well under systemd's TimeoutStartSec=600, so even if a source
# wedges (a hung headless Chromium launch, a stalled socket the per-request
# timeout doesn't cover, a load spike), the run still finishes within budget,
# publishes the sources that DID answer, and pushes its Kuma heartbeat instead of
# hanging until systemd SIGKILLs it (which is what took the refresh monitors down).
FETCH_DEADLINE = 300   # seconds
_fetch_deadline_hit = False  # set when a source blew the deadline (see fetch_all / __main__)


def _politeness_bucket(com):
    """Politeness bucket for a source: its host, so two requests never hit one
    site at once. Sources without a URL (reddit keys by sub) fall back to the
    fetcher type, which buckets same-provider sources together (all reddit, all
    meetup) — still strictly one-at-a-time per provider, and it serializes the
    reddit fetcher's shared rate-limit state for free."""
    f = com.get("fetch", {})
    url = f.get("url", "")
    if url:
        net = urlparse(url).netloc.lower()
        if net:
            return net
    return f.get("type", "manual")


def fetch_all(coms, http):
    """Fetch every source concurrently, kindly and safely, returning
    {id(com): FetchResult}. The caller then classifies in the original source
    order so dedupe tie-breaking stays deterministic.

      - a per-host lock serializes requests to the same site (never slam anyone),
      - a semaphore caps concurrent headless Chromium renders (Pi memory),
      - `manual` sources skip the network entirely.

    Fetchers never raise (errors ride inside FetchResult), so one bad site can't
    sink the pool; the shared Http session is safe here because same-host calls
    are serialized and urllib3's pool + the cookie jar are internally locked."""
    host_locks = {}
    locks_guard = threading.Lock()
    headless_sem = threading.BoundedSemaphore(HEADLESS_LIMIT)

    def host_lock(key):
        with locks_guard:
            return host_locks.setdefault(key, threading.Lock())

    def fetch_politely(com):
        ftype = com.get("fetch", {}).get("type", "manual")
        if ftype == "manual":
            return fetch(com, http)  # no network
        lock = host_lock(_politeness_bucket(com))
        if ftype in HEADLESS_FETCHER_TYPES:
            with headless_sem, lock:  # cap Chromium count, still one-per-host
                return fetch(com, http)
        with lock:
            return fetch(com, http)

    # Bound the whole fetch phase by a wall-clock deadline: any source still
    # running after FETCH_DEADLINE is skipped (recorded as an error, so it shows
    # in the per-source report) rather than blocking the run. We deliberately do
    # NOT use `with ThreadPoolExecutor(...)` — its __exit__ calls
    # shutdown(wait=True), which would re-hang on the wedged worker; we
    # shutdown(wait=False) and let a stuck thread die with the process instead.
    global _fetch_deadline_hit
    ex = ThreadPoolExecutor(max_workers=FETCH_WORKERS, thread_name_prefix="fetch")
    futs = {ex.submit(fetch_politely, com): com for com in coms}
    done, not_done = futures_wait(set(futs), timeout=FETCH_DEADLINE)

    results = {}
    for fut, com in futs.items():
        if fut in done:
            try:
                results[id(com)] = fut.result()
            except Exception as exc:  # noqa: BLE001 — a fetcher shouldn't raise, but never sink the run
                results[id(com)] = FetchResult(error=f"{type(exc).__name__}: {exc}")
        else:
            fut.cancel()  # cancels it if still queued; a running fetch keeps going (harmlessly)
            results[id(com)] = FetchResult(error=f"timed out (fetch phase > {FETCH_DEADLINE}s)")
            log(f"  ⏱  timed out, skipping source: {com.get('name')!r}")

    if not_done:
        _fetch_deadline_hit = True
    ex.shutdown(wait=False, cancel_futures=True)  # never block the run on a wedged worker
    return results


def log(msg):
    line = f"[{datetime.datetime.now().isoformat(timespec='seconds')}] {msg}"
    print(line)
    with open(RUN_LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def enrich_times(events, http):
    """Fill missing start times from each dated event's own linked page (cached
    HTTP, no render). Only touches one-off dated events that have no time — a
    weekly rule keeps its curated time. See scrapers/enrich.py for the extraction."""
    from scrapers.enrich import find_time_on_page
    filled = 0
    for ev in events:
        if ev.get("time") or not ev.get("date"):
            continue
        t = find_time_on_page(http, ev.get("url") or ev.get("source_url"))
        if t:
            ev["time"] = t
            filled += 1
    if filled:
        log(f"  enrich: recovered {filled} missing start time(s) from linked pages")


def previous_events():
    """Dated events from the artifact served by the LAST run — the memory that
    retain_started() carries already-started events forward from. Missing or
    unreadable (first run, corrupt write) → no memory, never a failed run."""
    try:
        with open(COMMUNITIES, encoding="utf-8") as fh:
            prev = json.load(fh)
        return [e for e in prev.get("events", []) if isinstance(e, dict) and e.get("date")]
    except (OSError, ValueError):
        return []


def write_ics_feed(events, today):
    """Emit the subscribable calendar.ics from the published events (never fatal)."""
    try:
        from pagegen.icsfeed import build_ics
        with open(CALENDAR_ICS, "wb") as fh:
            fh.write(build_ics(events, today))
    except Exception as exc:  # noqa: BLE001 — the feed is a nicety, not the artifact
        log(f"  ics feed skipped: {type(exc).__name__}: {exc}")


def write_rss_feed(events, today):
    """Emit the subscribable calendar.rss from the published events (never fatal)."""
    try:
        from pagegen.rssfeed import build_rss
        with open(CALENDAR_RSS, "wb") as fh:
            fh.write(build_rss(events, today))
    except Exception as exc:  # noqa: BLE001 — the feed is a nicety, not the artifact
        log(f"  rss feed skipped: {type(exc).__name__}: {exc}")


def write_landing_pages(artifact, today):
    """Static per-event/venue landing pages for search + sharing. Failure here
    must never sink a refresh — the calendar itself does not depend on them."""
    try:
        from pagegen import generate
        counts = generate(artifact, today, PAGES, WEB)
        log(f"  pages: {counts['events']} events, {counts['venues']} venues"
            f", {counts['expired']} expired, {counts['withdrawn']} withdrawn")
    except Exception as exc:  # noqa: BLE001 — isolation, same as the feed writers
        log(f"  pages: FAILED ({type(exc).__name__}: {exc})")


def ig_curators(registry):
    """Curator IG handles declared on the ig-events source (fetch.curators) — accounts
    that re-post other people's events, so their copy loses to the host group's own."""
    out = []
    for cat in registry.get("categories", []):
        for com in cat.get("communities", []):
            f = com.get("fetch") or {}
            if f.get("type") == "ig-events":
                out += f.get("curators") or []
            elif f.get("type") == "curiousastoria":
                # a website curator: its fetcher stamps the same provenance key, so the
                # curator passes treat its picks like a roundup account's re-posts
                out.append("curiousastoria")
    return out


def resolve_locations(events, registry):
    """Assign a geocodable venue to events whose feed carried no location.

    Two curation layers in sources.json, applied here so the geocode step can pin
    them:
      - a community's `venue` (a fixed address) fills any of its events that
        scraped without a location — for single-venue sources (a museum, a bar).
      - top-level `location_overrides` set a specific location by matching an
        event's `community` + a `title_contains`/`url_contains` substring — for
        sources whose events happen at DIFFERENT venues (a walking tour vs. an
        in-house exhibition) or a one-off. An override wins over the venue default.
    """
    venue_by_com = {c["name"]: c["venue"]
                    for cat in registry["categories"] for c in cat.get("communities", [])
                    if c.get("venue")}
    overrides = registry.get("location_overrides", [])
    applied = 0
    for ev in events:
        for o in overrides:
            if o.get("community") and o["community"] != ev.get("community"):
                continue
            tc, uc = o.get("title_contains"), o.get("url_contains")
            if tc and tc.lower() not in (ev.get("title") or "").lower():
                continue
            if uc and uc.lower() not in (ev.get("url") or "").lower():
                continue
            ev["location"] = o["location"]
            applied += 1
            break
        else:                                    # no override matched
            if not (ev.get("location") or "").strip():
                venue = venue_by_com.get(ev.get("community"))
                if venue:
                    ev["location"] = venue
                    applied += 1
    if applied:
        log(f"  locations: assigned a venue to {applied} events (venue default + overrides)")


def resolve_urls(events, registry):
    """Repoint an event's outbound link to a curated URL — for when the scraped
    link isn't the one a group wants people to land on (e.g. a vendor-signup post
    instead of the public announcement). Top-level `url_overrides`: [{community,
    title_contains?, date?, url}] — every provided field must match; matches
    `resolve_locations`'s override shape. Sets both `url` (what the frontend links
    to) and `source_url` (provenance) so the event points at the new post
    everywhere. One-off by nature, so scope tightly with title_contains/date."""
    overrides = registry.get("url_overrides", [])
    if not overrides:
        return
    applied = 0
    for ev in events:
        for o in overrides:
            if o.get("community") and o["community"] != ev.get("community"):
                continue
            if o.get("date") and o["date"] != ev.get("date"):
                continue
            tc = o.get("title_contains")
            if tc and tc.lower() not in (ev.get("title") or "").lower():
                continue
            ev["url"] = o["url"]
            ev["source_url"] = o["url"]
            applied += 1
            break
    if applied:
        log(f"  urls: repointed {applied} event(s) via url_overrides")


GEOCODE_RETRY_DAYS = 14


def fill_geocache(events, today):
    """Geocode any event location not already in the cache — the 6h job's "pin new
    sources automatically" step. Only un-cached locations hit the network, so steady
    state is ~free; a MISS is cached with a date and only retried after
    GEOCODE_RETRY_DAYS, so we never re-hammer Google for a name it can't place (the
    LLM /curate location pass fixes those by assigning a real venue). Isolated:
    a geocoder/network hiccup never aborts refresh — the cache just doesn't grow.
    Writes VENUES (the tracked data/<env>/venues.json when ASTORIA_VENUES points there,
    so new pins persist across dist rebuilds)."""
    try:
        with open(VENUES, encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    locs = sorted({" ".join((e.get("location") or "").split())
                   for e in events if e.get("location")})
    todo = []
    for loc in locs:
        ent = cache.get(loc)
        if ent is None:
            todo.append(loc)
        elif ent.get("lat") is None:                 # a cached miss — retry only if stale
            try:
                age = (today - datetime.date.fromisoformat(ent.get("tried", ""))).days
            except ValueError:
                age = GEOCODE_RETRY_DAYS
            if age >= GEOCODE_RETRY_DAYS:
                todo.append(loc)
    if not todo:
        return
    hits = misses = 0
    for loc in todo:
        try:
            hit = geocode(loc)
        except Exception:                            # noqa: BLE001 — never break refresh
            continue
        if hit:
            cache[loc] = {**hit, "name": loc, "verified": False}
            hits += 1
        else:
            cache[loc] = {"lat": None, "tried": today.isoformat()}
            misses += 1
    try:
        with open(VENUES, "w", encoding="utf-8") as fh:
            json.dump(dict(sorted(cache.items())), fh, indent=2, ensure_ascii=False)
    except OSError as e:
        log(f"  geocode fill: could not write {VENUES}: {e}")
        return
    log(f"  geocode fill: +{hits} pinned, {misses} unresolved (of {len(todo)} new locations)")
    commit_geocache()


def _git(*args):
    """Run git from CODE_ROOT (a dist inside the checkout, or src/). (rc, output)."""
    return run_git(CODE_ROOT, *args)


def commit_geocache():
    """Commit the geocode-cache growth this run just wrote.

    The refresh writes the *tracked* data/<env>/venues.json, but the 05:00 dupe
    self-heal job refuses to start on a dirty tree — its rollback path is `git
    reset --hard`, so running dirty would eat uncommitted work. Left alone the
    two collide: on any night the refresh pins a new venue, the dupes job aborts
    until a human commits by hand (it did on 2026-08-09 and 2026-08-11). So the
    writer cleans up after itself.

    Scoped to VENUES via `git commit -- <path>`, so unrelated dirty or staged
    work in the tree is never swept in. Never pushes (the repo still goes to
    origin by hand) and never fails the refresh — a git problem here is worth a
    log line, not a lost run. Set ASTORIA_NO_AUTOCOMMIT=1 to opt out.
    """
    if os.environ.get("ASTORIA_NO_AUTOCOMMIT"):
        return
    if _git("ls-files", "--error-unmatch", "--", VENUES)[0] != 0:
        return                                       # not a tracked repo file (e.g. a dist copy)
    rc, dirty = _git("status", "--porcelain", "--", VENUES)
    if rc != 0 or not dirty.strip():
        return                                       # unchanged — nothing to commit
    rel = repo_relative(CODE_ROOT, VENUES)
    heal_stale_index_lock(CODE_ROOT, log)
    rc, out = _git("commit", "-q", "-m",
                   f"chore(data): geocode cache growth ({rel})", "--", VENUES)
    if rc != 0:
        log(f"  geocode fill: could not commit {rel}: {out.strip()[:200]}")
    else:
        log(f"  geocode fill: committed {rel}")


def stamp_coords(events):
    """Add lat/lng to each event from the venues.json geocode cache (pure lookup,
    no network — `make geocode` fills the cache). Events whose location isn't cached
    (or that have no location) just stay un-pinned and drop off the map."""
    try:
        with open(VENUES, encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    if not cache:
        return
    matched = 0
    for ev in events:
        hit = cache.get(" ".join((ev.get("location") or "").split()))
        if hit and "lat" in hit and "lng" in hit:
            ev["lat"], ev["lng"] = hit["lat"], hit["lng"]
            matched += 1
    log(f"  geocode: pinned {matched}/{len(events)} events from {len(cache)} cached venues")


def pick_reddit_sub(registry, http):
    """Reddit allows ~1 request per rate-limit window, so rotate which subreddit
    gets the fresh fetch each run (the rest yield). Persists a small counter."""
    subs = sorted({c["fetch"]["sub"] for cat in registry["categories"]
                   for c in cat["communities"]
                   if c.get("fetch", {}).get("type") == "reddit"})
    if not subs:
        return
    try:
        with open(REDDIT_ROTATION, encoding="utf-8") as fh:
            n = json.load(fh).get("n", 0)
    except (OSError, ValueError):
        n = 0
    http.reddit_chosen_sub = subs[n % len(subs)]
    try:
        with open(REDDIT_ROTATION, "w", encoding="utf-8") as fh:
            json.dump({"n": (n + 1) % 1_000_000}, fh)
    except OSError:
        pass
    log(f"  reddit: fetching r/{http.reddit_chosen_sub} this run "
        f"({len(subs)} subs rotating)")


def main():
    with open(SOURCES, encoding="utf-8") as fh:
        registry = json.load(fh)
    set_venue_aliases(registry.get("venue_aliases", {}))
    http = Http()
    pick_reddit_sub(registry, http)
    today = datetime.date.today()

    artifact = copy.deepcopy(registry)
    scraped = []
    scraped_communities = set()  # communities a live scrape supersedes curation for
    report = []  # per-source diagnostics

    # Prune permanently-closed venues. A community with "status": "closed" is a
    # tombstone kept in sources.json (so discovery won't re-suggest it) but dropped
    # from the served artifact entirely — no card, no scrape, no events.
    closed = set()
    for cat in artifact["categories"]:
        keep = []
        for com in cat["communities"]:
            if com.get("status") == "closed":
                closed.add(com["name"])
            else:
                keep.append(com)
        cat["communities"] = keep
    if closed:
        log(f"skipping {len(closed)} closed venue(s): {', '.join(sorted(closed))}")

    # Flatten to a single ordered list (preserving source order for deterministic
    # dedupe tie-breaking), fetch every source concurrently but politely, then
    # classify below in that same original order.
    all_coms = []
    for cat in artifact["categories"]:
        for com in cat["communities"]:
            com["_community"] = com["name"]
            com["_category"] = cat["id"]
            all_coms.append(com)
    results = fetch_all(all_coms, http)

    for rank, com in enumerate(all_coms):
        ftype = com.get("fetch", {}).get("type", "manual")
        result = results[id(com)]
        # source order = authority (dedupe_subset's provenance tie-break); internal
        for ev in result.events:
            ev["_src_rank"] = rank

        # classify the outcome
        if ftype == "manual":
            status = "manual"
        elif result.error:
            status = "error"
        elif result.events:
            status = "ok"
        elif ftype in EVENT_FETCHER_TYPES:
            status = "empty"        # a scraper that should yield events didn't
        elif ftype in SIGNAL_ONLY_FETCHER_TYPES:
            status = "signal"       # freshness-only, empty is fine (note says why)
        elif result.last_activity:
            status = "signal"
        else:
            status = "empty"

        entry = {"name": com["name"], "type": ftype, "status": status,
                 "events": len(result.events),
                 "detail": result.error or result.note}
        report.append(entry)
        if status == "error":
            log(f"  ✗ {com['name']} [{ftype}]: {result.error}")
        elif status == "empty" and ftype in EVENT_FETCHER_TYPES:
            log(f"  ? {com['name']} [{ftype}]: 0 events — {result.note or 'no detail'}")

        if result.last_activity:
            com["last_activity"] = result.last_activity
        if result.events:
            scraped_communities.add(com["name"])
            scraped.extend(result.events)

        # internal-only fields never reach the served file
        com.pop("_community", None)
        com.pop("_category", None)
        com.pop("fetch", None)

    counts = {s: sum(1 for r in report if r["status"] == s)
              for s in ("ok", "empty", "error", "signal", "manual")}
    n_ok, n_empty, n_err, n_manual = (counts["ok"], counts["empty"],
                                      counts["error"], counts["manual"])

    # A live scrape is authoritative for its community: drop that community's
    # hand-curated events (they're the fallback for sources that DIDN'T scrape).
    # Remaining curated events go first so they win any dedupe ties.
    artifact.pop("discovery_denylist", None)   # discover.py config, not served
    manual = [e for e in artifact.pop("manual_events", [])
              if e.get("community") not in scraped_communities
              and e.get("community") not in closed]
    for e in manual:
        e["_src_rank"] = -1          # curated rows go first and win source-order ties
    dedup_report = []  # audit of every merge: {method, dropped, kept}
    superseded = apply_dupe_supersedes(manual + scraped, registry.get("dupe_supersedes", []), dedup_report)
    # a source's later same-night showings sit out the dedupe chain (see the docstring)
    superseded, showings = split_second_showings(superseded)
    showings = [e for e in showings if within_window(e, today, WINDOW_WEEKS)]
    dated, recurring = [], []
    for ev in dedupe(superseded, dedup_report):
        if ev.get("recurring") and not ev.get("date"):
            recurring.append(ev)
        elif within_window(ev, today, WINDOW_WEEKS):
            dated.append(ev)
    # drop dated events already covered by a recurring rule (e.g. an IG-dated
    # "Trivia Tuesday" folding into the venue's weekly trivia rule), then collapse
    # cross-source duplicates, then flood-guard repeating series
    dated = suppress_recurring_dups(dated, recurring, dedup_report)
    dated = dedupe_title_date(dated, dedup_report)
    dated = dedupe_subset(dated, dedup_report)
    dated = dedupe_fuzzy(dated, dedup_report)
    dated = dedupe_primary(dated, dedup_report)
    dated = dedupe_presenter_listing(dated, dedup_report)
    dated = dedupe_same_source(dated, dedup_report)
    dated = dedupe_same_account(dated, dedup_report)
    dated = dedupe_curators(dated, ig_curators(registry), dedup_report)
    dated = prefer_primary_over_curator(dated, ig_curators(registry), dedup_report)
    dated, trimmed = cap_series(dated + showings, max_per=8)
    # hold the surviving showings out of merge_retained too (it re-runs title+date)
    showing_ids = {id(e) for e in showings}
    showings = [e for e in dated if id(e) in showing_ids]
    dated = [e for e in dated if id(e) not in showing_ids]
    if trimmed:
        log(f"  flood guard: trimmed {trimmed} excess instances of repeating series")
    enrich_times(dated, http)
    # Carry forward what already started but a source has since delisted. Fresh
    # copies go first so the title+date and fuzzy passes let them win over memory.
    retained = retain_started(previous_events(), dated, datetime.datetime.now(), RETAIN_DAYS)
    if retained:
        n_before = len(dated)
        # A defer'd event that has since started looks, to retain_started, exactly
        # like a source that delisted an event it's still running — so it comes
        # back from the previous artifact even though apply_dupe_supersedes already
        # dropped it above. merge_retained re-applies supersedes, and also lets a
        # carried-forward venue listing beat a fresh curator re-post of it.
        dated = merge_retained(dated, retained, registry.get("dupe_supersedes", []),
                               ig_curators(registry), dedup_report)
        log(f"  retained {len(dated) - n_before} already-started event(s) delisted by "
            f"their source (last {RETAIN_DAYS} days)")
    dated += showings
    n_retained = sum(1 for e in dated if e.get("retained"))
    dated.sort(key=lambda e: (e["date"], e.get("time") or "99:99"))
    artifact["events"] = dated + recurring
    # Internal-only fields (leading underscore) are dedupe scaffolding, not part of
    # the published event schema — strip them before the artifact is written.
    for ev in artifact["events"]:
        for k in [k for k in ev if k.startswith("_")]:
            del ev[k]
    resolve_locations(artifact["events"], registry)
    resolve_urls(artifact["events"], registry)
    fill_geocache(artifact["events"], today)
    stamp_coords(artifact["events"])
    write_ics_feed(artifact["events"], today)
    write_rss_feed(artifact["events"], today)
    write_landing_pages(artifact, today)

    stamp = today.isoformat()
    artifact["generated_at"] = stamp
    artifact["checked_on"] = stamp
    artifact["source"] = "auto-refreshed from known sources (refresh.py)"
    ran_at = datetime.datetime.now().isoformat(timespec="seconds")
    # parser problems worth fixing: event-yielding scrapers that errored or came
    # back empty (manual/rss/reddit are excluded — empty is expected for them).
    problems = [r for r in report
                if r["status"] == "error"
                or (r["status"] == "empty" and r["type"] in EVENT_FETCHER_TYPES)]
    artifact["refresh"] = {
        "ran_at": ran_at,
        "sources_ok": n_ok, "sources_empty": n_empty, "sources_error": n_err,
        "sources_manual": n_manual,
        "events_scraped": len(scraped), "events_published": len(artifact["events"]),
        "events_retained": n_retained,
        "parser_problems": len(problems),
    }

    # full per-source diagnostics -> dist/<env>/data/refresh_report.json
    # (see `make refresh-report`)
    with open(REFRESH_REPORT, "w", encoding="utf-8") as fh:
        json.dump({"ran_at": ran_at, "problems": problems,
                   "sources": sorted(report, key=lambda r: (r["status"] != "error",
                                                             r["status"] != "empty",
                                                             r["name"]))},
                  fh, indent=2, ensure_ascii=False)

    # dedupe audit -> dist/<env>/data/dedupe_report.json (which events merged, by
    # what method). Only log merges that touch a SERVED event (within-window or
    # recurring) — the first dedupe runs pre-window, so intra-source dups of past
    # events are noise.
    audit_fields = ("title", "date", "time", "community", "source_url", "recurring")

    def slim(e):
        return {k: e.get(k) for k in audit_fields} if e else None

    def served(e):
        return bool(e and (e.get("recurring") or within_window(e, today, WINDOW_WEEKS)))

    pairs = [{"method": r["method"], "dropped": slim(r["dropped"]), "kept": slim(r["kept"])}
             for r in dedup_report if served(r["kept"]) or served(r["dropped"])]
    with open(DEDUPE_REPORT, "w", encoding="utf-8") as fh:
        json.dump({"ran_at": ran_at, "merged": len(pairs), "pairs": pairs},
                  fh, indent=2, ensure_ascii=False)
    if pairs:
        log(f"  dedupe: merged {len(pairs)} duplicate/near-duplicate served events")

    # validate before swapping in
    assert artifact["categories"], "no categories"
    assert isinstance(artifact["events"], list), "events must be a list"

    tmp = COMMUNITIES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:          # closed (flushed) before the swap
        json.dump(artifact, fh, indent=2, ensure_ascii=False)
    if os.path.exists(COMMUNITIES):
        os.replace(COMMUNITIES, COMMUNITIES + ".bak")
    os.replace(tmp, COMMUNITIES)

    log(f"refresh ok — sources ok/empty/err/signal/manual="
        f"{n_ok}/{n_empty}/{n_err}/{counts['signal']}/{n_manual}, "
        f"{len(scraped)} scraped, {len(artifact['events'])} published")
    if problems:
        log(f"  {len(problems)} parser problem(s) to fix — see {os.path.basename(REFRESH_REPORT)} "
            f"or `make refresh-report`")
    print_source_report(report)
    return 0


STATUS_ICONS = {"ok": "✅", "empty": "⚠️ ", "error": "❌", "signal": "📡", "manual": "🔒"}


def print_source_report(report):
    """Per-source line for EVERY source (to stdout, not the log file)."""
    order = {"error": 0, "empty": 1, "ok": 2, "signal": 3, "manual": 4}
    print("\n" + "─" * 72)
    print("PER-SOURCE REPORT")
    print("─" * 72)
    for r in sorted(report, key=lambda r: (order.get(r["status"], 9),
                                           -r["events"], r["name"])):
        ev = f"{r['events']:>3} ev" if r["events"] else "  –  "
        detail = f"  — {r['detail']}" if r.get("detail") else ""
        print(f"  {STATUS_ICONS.get(r['status'], '  ')} {ev}  {r['name'][:30]:30} "
              f"[{r['type']}]{detail}")


if __name__ == "__main__":
    try:
        rc = main()
    except Exception as exc:
        log(f"refresh FAILED: {type(exc).__name__}: {exc}")
        raise
    if _fetch_deadline_hit:
        # A fetch worker is still wedged. ThreadPoolExecutor joins its worker
        # threads at interpreter exit, so a normal sys.exit() would re-hang us
        # past systemd's TimeoutStartSec and cost the heartbeat. Everything is
        # already persisted (the output + geocode cache are written in main, and
        # there are no atexit flushes), so force a prompt clean exit — the stuck
        # thread dies with the process (systemd reaps any orphaned Chromium).
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(rc if rc is not None else 0)
    sys.exit(rc)
