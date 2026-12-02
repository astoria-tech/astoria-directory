"""Deterministic recurring-rule drift detector (no LLM).

The recurring `manual_events` (bar trivia/bingo, group runs, food-pantry hours…)
are curated because the venue sites rarely publish a machine-readable calendar or
a start time. This tool re-checks them programmatically: for each curated rule it
fetches the venue page and looks for the rule's activity (trivia/bingo/run/…) and
its weekday. It never rewrites rules — it CLASSIFIES each one so a human sees when
a page stops corroborating what we publish:

  confirmed   — page mentions the activity AND the rule's weekday near it
  review      — page reachable but the rule isn't corroborated in the static HTML
                (weekday may have changed, OR the schedule is JS-rendered) — the
                `detail` says which, and names any *other* weekday found near the
                activity (that's the likely drift)
  unreachable — social-only (Instagram/Discord/Facebook), fetch error, or dead site

Run:  .venv/bin/python scripts/verify_rules.py         (writes data/rule_report.json)
Cadence: cheap HTTP only; good for a weekly timer alongside discover.
"""
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scrapers.http import Http
from scrapers.normalize import WEEKDAYS  # {'monday':'Mon', ...}
from scrapers.paths import RULE_REPORT, SOURCES, ensure_data_dir

ABBR_TO_NAMES = {abbr: name for name, abbr in WEEKDAYS.items()}
# activity keyword (as it appears in a rule title) -> synonyms to look for on the page
ACTIVITIES = {
    "trivia": ["trivia", "quiz"],
    "bingo": ["bingo"],
    "karaoke": ["karaoke"],
    "open mic": ["open mic", "open-mic"],
    "magic": ["magic", "mtg"],
    "drum": ["drum"],
    "yoga": ["yoga"],
    "run": ["run", "runners"],
    "track": ["track", "workout"],
    "food pantry": ["pantry", "food distribution"],
    "board game": ["board game", "boardgame"],
    "meditation": ["meditation", "meditat"],
    "tech": ["tech", "coffee"],
    "meeting": ["meeting", "board meeting"],
}
SOCIAL_HOSTS = ("instagram.com", "discord.", "facebook.com", "disboard.org")
WINDOW = 90  # chars around an activity mention to look for a weekday


def iter_named_entries(o):
    if isinstance(o, dict):
        if "name" in o and "url" in o:
            yield o
        for v in o.values():
            yield from iter_named_entries(v)
    elif isinstance(o, list):
        for v in o:
            yield from iter_named_entries(v)


def activity_terms(title):
    """Synonyms to search the page for, based on the rule title. Longest key first
    so 'board game' wins over 'game'."""
    tl = title.lower()
    for key in sorted(ACTIVITIES, key=len, reverse=True):
        if key in tl:
            return key, ACTIVITIES[key]
    return None, []


def page_text(http, url):
    """Fetch + strip a page to lowercased visible text, or None if unreachable."""
    if any(h in url for h in SOCIAL_HOSTS):
        return None
    try:
        html = http.get_text(url)
    except Exception:  # noqa: BLE001 — dead/blocked site → unreachable
        return None
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).lower()


def weekday_near(text, terms, want_names):
    """Scan each activity mention's ±WINDOW window for weekday names. Returns
    (matched_wanted, other_days_found)."""
    day_re = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")s?\b")
    matched, others = False, set()
    for term in terms:
        for m in re.finditer(re.escape(term), text):
            window = text[max(0, m.start() - WINDOW): m.end() + WINDOW]
            for d in day_re.findall(window):
                if d in want_names:
                    matched = True
                else:
                    others.add(d)
    return matched, others


def classify(rule, text):
    """-> (verdict, detail)."""
    title = rule["title"]
    byday = rule.get("recurring", {}).get("byday")
    want_names = {ABBR_TO_NAMES.get(byday)} if byday else set()
    key, terms = activity_terms(title)
    if text is None:
        return "unreachable", "social-only / fetch failed"
    if not key:
        return "review", "no activity keyword derivable from title"
    if not any(t in text for t in terms):
        return "review", f"'{key}' not found in static HTML (may be JS-rendered)"
    matched, others = weekday_near(text, terms, want_names)
    if matched:
        return "confirmed", f"page confirms {key} on {ABBR_TO_NAMES.get(byday)}"
    if others:
        return "review", (f"'{key}' found but near {sorted(others)}, not "
                          f"{ABBR_TO_NAMES.get(byday)} — possible day drift")
    return "review", f"'{key}' found but no weekday near it to confirm {ABBR_TO_NAMES.get(byday)}"


def main():
    src = json.load(open(SOURCES, encoding="utf-8"))
    url_by_name = {s["name"]: s.get("url") for s in iter_named_entries(src)}
    rules = [e for e in src.get("manual_events", []) if e.get("recurring")]

    by_comm = defaultdict(list)
    for r in rules:
        by_comm[r["community"]].append(r)

    http = Http(cache_ttl=6 * 3600)
    results, cache = [], {}
    for comm, comm_rules in sorted(by_comm.items()):
        url = url_by_name.get(comm)
        if url not in cache:
            cache[url] = page_text(http, url) if url else None
        text = cache[url]
        for rule in comm_rules:
            verdict, detail = classify(rule, text)
            results.append({
                "community": comm, "title": rule["title"],
                "byday": rule.get("recurring", {}).get("byday"),
                "time": rule.get("time"), "url": url,
                "verdict": verdict, "detail": detail,
            })

    order = {"review": 0, "unreachable": 1, "confirmed": 2}
    results.sort(key=lambda r: (order[r["verdict"]], r["community"]))
    ensure_data_dir()
    json.dump(results, open(RULE_REPORT, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

    icon = {"confirmed": "✅", "review": "⚠️ ", "unreachable": "🔒"}
    counts = defaultdict(int)
    print(f"{'RULE':52} {'DAY':4} VERDICT")
    print("-" * 100)
    for r in results:
        counts[r["verdict"]] += 1
        label = f"{r['community']} — {r['title']}"[:50]
        print(f"{icon[r['verdict']]} {label:50} {r['byday'] or '--':4} {r['detail']}")
    print("\nsummary:", dict(counts))
    print(f"wrote {RULE_REPORT}")


if __name__ == "__main__":
    main()
