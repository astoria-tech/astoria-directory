"""Carry forward events that already started but vanished from their source.

The refresh rebuilds the artifact from scratch every run, and several sources
(Meetup, Squarespace, ig-parser, ...) delist an event the moment it starts. So a
10 AM event was gone from the calendar by the 12:15 run — "today's earlier
events" only ever survived until the next rebuild. This module gives the refresh
a memory: the PREVIOUS served artifact is the source of truth for what already
happened.

The rule is deliberately narrow so it can't resurrect cancellations:

  - only events whose start is already behind `now` (dated before today, or dated
    today with a start time <= now; a timeless event on today counts as started).
    An event that disappears BEFORE its start time is dropped exactly as before —
    sources archive started events, but they delete cancelled ones;
  - only within a rolling `days` window (older ones age out);
  - only when the fresh scrape has no event with the same normalized title on the
    same date — a source that still lists the event always wins, so nothing is
    duplicated or served stale.

Because the previous artifact includes earlier carried events, retention chains
run to run until the window closes. Carried events are stamped `retained: True`
(the audit trail; the frontend ignores it).
"""
import copy
import datetime

from scrapers.normalize import (
    apply_dupe_supersedes,
    dedupe_fuzzy,
    dedupe_title_date,
    normalize_title,
    prefer_primary_over_curator,
)


def _key(e):
    return (normalize_title(e.get("title"), e.get("community")), e.get("date"))


def _parse_date(s):
    try:
        return datetime.date.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def _started(e, day, now):
    """True once the event's start is at/behind `now`."""
    if day < now.date():
        return True
    t = e.get("time")
    if not t:
        return True          # all-day / timeless: started once its day arrived
    try:
        h, m = map(int, t.split(":"))
    except ValueError:
        return True
    return datetime.datetime.combine(day, datetime.time(h, m)) <= now


def retain_started(previous, fresh, now, days=7):
    """Events from `previous` (last run's artifact) worth carrying into this run:
    dated, already started by `now`, within the last `days` days, and absent from
    `fresh` by (normalized title, date). Returns copies marked `retained: True`."""
    today = now.date()
    floor = today - datetime.timedelta(days=days)
    seen = {_key(e) for e in fresh}
    out = []
    for e in previous:
        day = _parse_date(e.get("date"))
        if day is None or day > today or day < floor:
            continue
        if not _started(e, day, now) or _key(e) in seen:
            continue
        kept = copy.deepcopy(e)
        kept["retained"] = True
        out.append(kept)
    return out


def merge_retained(dated, retained, supersedes=(), curators=(), report=None):
    """Fold carried-forward events back into this run's fresh `dated` list.

    Fresh copies go first, so the title+date and fuzzy passes let a source that still
    lists the event win over memory. Supersedes are re-applied because a defer'd
    event that has since started looks, to retain_started, exactly like a source
    that delisted an event it's still running.

    prefer_primary_over_curator runs here too. A venue delists its OWN listing at
    start time (MoMI's ical, a Meetup), while a curator roundup posted that morning
    is still fresh — so a curator paraphrase ("Carnival of Souls (screening)") sat
    beside the venue's carried-forward "Carnival of Souls" for the rest of the day.
    The retained copy has no `_ig_source` (underscore fields never reach the
    artifact), so it counts as a primary, which is right: memory only ever holds what
    the last run published, and the curator copy is the newcomer."""
    merged = apply_dupe_supersedes(list(dated) + list(retained), list(supersedes or []),
                                   report)
    out = dedupe_title_date(merged, report)
    out = prefer_primary_over_curator(out, curators, report)
    return dedupe_fuzzy(out, report)
