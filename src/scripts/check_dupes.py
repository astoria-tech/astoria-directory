#!/usr/bin/env python3
"""Residual-duplicate audit for the PUBLISHED calendar (curate health pass, no LLM).

The refresh pipeline already runs conservative, deterministic dedupe passes
(normalize.py) — but they mostly merge *within a venue* and only when titles
match up to a subtitle. That caution is by design (it must never fold two genuinely
different simultaneous events together). This check is the other side of that coin:
it looks at what SURVIVED and flags event PAIRS a human would probably call the same
event but the pipeline deliberately left separate — the same show listed by two
sources under slightly different venue names, an aggregator copy whose title drifted,
a cross-posted event. A curator then decides: add a source-specific fix / a
`location_override`, drop a redundant source, or (often) leave it — it's a real
distinct event.

It never edits anything. It prints suspected clusters and writes a report. If it's
noisy, raise the thresholds below — the goal is a short, human-reviewable list.

Run:  make check-dupes ENV=dev        (reads the deployed dist's communities.json)
"""
import json
import os
import sys
from itertools import combinations

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scrapers.normalize import (
    fused_match,
    is_second_showing,
    normalize_title,
    set_venue_aliases,
    significant_tokens,
    times_close,
    venue_key,
)
from scrapers.paths import COMMUNITIES, DUPE_CHECK_REPORT, SOURCES, ensure_data_dir

# Tunables — raise to quiet the check, lower to cast a wider net. The MIN_SHARED=3
# floor mirrors the pipeline's fuzzy/primary passes: distinctive multi-word names
# match, generic ones ("Trivia Night", "Kids Class") fall below it, so two different
# venues each running their own "Trivia Night" on the same night aren't flagged.
JACCARD = 0.6          # significant-token overlap that counts as "same-ish title"
MIN_SHARED = 3         # ...and require at least this many shared significant tokens
DISTINCTIVE = 2        # a cross-venue identical title needs >= this many sig tokens


def _jaccard(a, b):
    return len(a & b) / len(a | b) if (a or b) else 0.0


def _pair_reason(e1, e2):
    """Why (if at all) this same-date pair looks like a duplicate. None = not flagged.
    Tuned to surface distinctive same-show double-listings, not generic same-activity
    coincidences — a curator adjudicates each; some are genuinely distinct events."""
    if is_second_showing(e1, e2):   # matinee + evening off one page: not a dup
        return None
    t1 = normalize_title(e1.get("title"), e1.get("community"))
    t2 = normalize_title(e2.get("title"), e2.get("community"))
    same_venue = venue_key(e1.get("community")) == venue_key(e2.get("community"))

    # Identical normalized title on the same date. Same venue → a real dup that slipped
    # the key (differing community strings / a subtitle). Different venue → only when
    # the title is DISTINCTIVE (a named show/band), never a generic "Open Mic".
    if t1 and t1 == t2:
        if same_venue:
            return "identical title, same venue + date"
        if len(significant_tokens(t1)) >= DISTINCTIVE:
            return "identical distinctive title, different venue"
        return None

    s1, s2 = significant_tokens(e1.get("title")), significant_tokens(e2.get("title"))
    shared = s1 & s2
    if len(shared) >= MIN_SHARED and _jaccard(s1, s2) >= JACCARD and times_close(
        e1.get("time"), e2.get("time"), tol=90
    ):
        venue = "same venue" if same_venue else "different venue"
        return (f"{int(_jaccard(s1, s2) * 100)}% title overlap "
                f"({', '.join(sorted(shared))}), {venue}")

    # Same venue at the SAME EXACT minute, sharing 2 distinctive words: too weak to
    # merge automatically (the pipeline's >=3 floor is what stops "Kids Art Class" and
    # "Kids Music Class" folding together) but well worth a human's eye. This is the
    # aggregator-vs-primary case: a curator account and the group's own account posting
    # the same thing in different words. SURFACING only — the curator decides.
    if (same_venue and e1.get("time") and e1.get("time") == e2.get("time")
            and (len(shared) >= 2
                 or fused_match(e1.get("title"), e2.get("title")))):
        note = (', '.join(sorted(shared)) if len(shared) >= 2
                else "run-together name match")
        return (f"same venue + exact time, shares {note} "
                f"(below the auto-merge floor — check by hand)")
    return None


def find_clusters(events):
    """Group flagged same-date pairs into connected clusters (union-find)."""
    dated = [e for e in events if e.get("date")]
    parent = list(range(len(dated)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    reasons = {}
    by_date = {}
    for idx, e in enumerate(dated):
        by_date.setdefault(e["date"], []).append(idx)

    for _, idxs in by_date.items():
        for i, j in combinations(idxs, 2):
            reason = _pair_reason(dated[i], dated[j])
            if reason:
                parent[find(i)] = find(j)
                reasons[frozenset((i, j))] = reason

    clusters = {}
    for i in range(len(dated)):
        if any(i in pair for pair in reasons):
            clusters.setdefault(find(i), set()).add(i)

    out = []
    for members in clusters.values():
        members = sorted(members)
        pair_reasons = sorted({r for k, r in reasons.items() if k & set(members)})
        out.append({
            "date": dated[members[0]]["date"],
            "reasons": pair_reasons,
            "events": [{
                "title": dated[i].get("title"),
                "community": dated[i].get("community"),
                "time": dated[i].get("time"),
                "url": dated[i].get("url"),
            } for i in members],
        })
    out.sort(key=lambda c: c["date"])
    return out


def main():
    if not os.path.exists(COMMUNITIES):
        sys.exit(f"no communities.json at {COMMUNITIES} — run `make deploy ENV=<env>` first")
    events = json.load(open(COMMUNITIES))["events"]
    # Key venues the way the refresh did: resolve the curated spelling aliases
    # (sources.json `venue_aliases`) so two spellings of one venue count as the
    # same venue here too, not just inside the pipeline's dedupe passes.
    if os.path.exists(SOURCES):
        set_venue_aliases(json.load(open(SOURCES)).get("venue_aliases", {}))
    clusters = find_clusters(events)

    print(f"scanned {len([e for e in events if e.get('date')])} dated events")
    if not clusters:
        print("no suspected residual duplicates ✓")
    else:
        print(f"\n{len(clusters)} suspected duplicate cluster(s) — review each "
              "(may be a real distinct event):\n")
        for c in clusters:
            print(f"  {c['date']}  [{'; '.join(c['reasons'])}]")
            for e in c["events"]:
                print(f"     • {e['title']}  —  {e['community']}"
                      f"{('  @' + e['time']) if e.get('time') else ''}")
                print(f"       {e.get('url')}")
            print()

    ensure_data_dir()
    json.dump({"clusters": clusters, "scanned": len(events)},
              open(DUPE_CHECK_REPORT, "w"), indent=2)
    print(f"wrote {DUPE_CHECK_REPORT}")


if __name__ == "__main__":
    main()
