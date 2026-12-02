"""Read-only brief of a deployed env for the nightly curate agent: per-source status
from the last refresh, events per community, unpinned events, and the dupe review
queue's open (UNCERTAIN, upcoming) entries. Exists so the unattended agent never
needs an arbitrary `python -c` grant to see the same numbers.

    .venv/bin/python src/scripts/curate_brief.py [dev|prod] [--json]
"""
import collections
import datetime
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def open_queue_entries(queue, today):
    """Queue entries still awaiting a ruling: marked UNCERTAIN/ambiguous/likely
    (not a settled 'NOT a duplicate') and dated today or later."""
    out = []
    for i, q in enumerate(queue):
        why = (q.get("why_deferred") or "").lstrip().upper()
        settled = why.startswith("NOT A DUPLICATE") or q.get("ruled_on")
        if not settled and (q.get("date") or "") >= today:
            out.append({"index": i, **q})
    return out


def brief(env, today=None):
    today = today or datetime.date.today().isoformat()
    data = os.path.join(REPO, "dist", env, "data")
    comm = _load(os.path.join(data, "communities.json"), {"events": []})
    report = _load(os.path.join(data, "refresh_report.json"), {"sources": []})
    queue = _load(os.path.join(REPO, "data", env, "dupe_review_queue.json"), [])
    events = comm.get("events", [])
    return {
        "env": env,
        "ran_at": report.get("ran_at"),
        "event_count": sum(1 for e in events if e.get("date")),
        "per_community": dict(collections.Counter(e.get("community") for e in events)),
        "problem_sources": [
            {k: s.get(k) for k in ("name", "type", "status", "events", "detail")}
            for s in report.get("sources", []) if s.get("status") in ("error", "empty")],
        "unpinned": [
            {k: e.get(k) for k in ("date", "community", "location", "title", "url")}
            for e in events if not e.get("lat")],
        "open_dupe_queue": open_queue_entries(queue, today),
    }


def main(argv):
    env = next((a for a in argv if a in ("dev", "prod")), "dev")
    b = brief(env)
    if "--json" in argv:
        print(json.dumps(b, indent=1))
        return 0
    print(f"[{env}] refresh ran {b['ran_at']} — {b['event_count']} dated events")
    print(f"\nPROBLEM SOURCES ({len(b['problem_sources'])}):")
    for s in b["problem_sources"]:
        print(f"  {s['status']:5} {s['name']} [{s['type']}] — {(s['detail'] or '')[:160]}")
    print(f"\nUNPINNED EVENTS ({len(b['unpinned'])}):")
    for e in b["unpinned"]:
        print(f"  {e['date']} {e['community']} | {e['location'] or '(none)'} | {e['title']} | {e['url']}")
    print(f"\nOPEN DUPE-QUEUE ENTRIES ({len(b['open_dupe_queue'])}):")
    for q in b["open_dupe_queue"]:
        names = " / ".join(f"{m.get('title')} ({m.get('community')})" for m in q.get("members", []))
        print(f"  #{q['index']} {q.get('date')}: {names}\n      {(q.get('why_deferred') or '')[:200]}")
    print("\nEVENTS PER COMMUNITY:")
    for k, v in sorted(b["per_community"].items(), key=lambda kv: (-kv[1], kv[0] or "")):
        print(f"  {v:4}  {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
