"""Squarespace Commerce fetcher, for a studio that sells its workshops as STORE
PRODUCTS rather than through a Squarespace events collection (that one is
`squarespace`). `<store page>?format=json` returns every product as an `items`
row; a workshop's sessions are its variants, one per date, named by an option
called "Date"/"Dates" whose value is free text ("Sat 12/19/26 12:00pm-5:00pm",
"Wed 12/16 6:30pm-9:30pm"). A one-session product has no variants and states its
date in the description instead ("🗓️ Sunday, December 20th 3:30pm-6:30pm").

Each future session becomes one event linking to the product page. Sold-out
sessions are kept (the class still happens). Description dates are only trusted
when they carry a clock time, so a passing "since 2019" or "order by 12/10" can't
become an event. Year-less dates go through `sessions.find_sessions`, which checks
the stated weekday so last month's leftover variants aren't pushed a year ahead.

Config: {"type": "sqsproducts", "url": "<store page>", "exclude_titles"?: [...]}
Sources first wired: Home Ec NYC (2026-12-19)."""
import html as htmllib
import re
from datetime import date
from urllib.parse import urljoin

from .normalize import FetchResult, called_off, make_event
from .sessions import find_sessions

_TAGS = re.compile(r"<[^>]+>")


def _plain(s):
    return htmllib.unescape(_TAGS.sub(" ", s or ""))


def _product_sessions(item, today):
    sc = item.get("structuredContent") or {}
    out = []
    for v in sc.get("variants") or []:
        for key, val in (v.get("attributes") or {}).items():
            if "date" in key.lower():
                out += find_sessions(val, today)
    if not out:
        text = _plain(item.get("body") or "") + " " + _plain(item.get("excerpt") or "")
        out = [s for s in find_sessions(text, today) if s[1]]
    seen, uniq = set(), []
    for s in out:
        if s[:2] not in seen:
            seen.add(s[:2])
            uniq.append(s)
    return uniq


def fetch(source, http):
    cfg = source["fetch"]
    base = cfg["url"]
    data = http.get_json(base + ("&" if "?" in base else "?") + "format=json")
    items = data.get("items") or []
    exclude = [t.lower() for t in (cfg.get("exclude_titles") or ())]
    today = date.today()
    iso_today = today.isoformat()

    events, excluded = [], 0
    for it in items:
        title = " ".join((it.get("title") or "").split())
        if not title or called_off(title):
            continue
        if exclude and any(t in title.lower() for t in exclude):
            excluded += 1
            continue
        url = urljoin(base, it.get("fullUrl") or "")
        for day, start, end in _product_sessions(it, today):
            if day < iso_today:
                continue
            ev = make_event(source, title=title, date_=day, time=start, end=end,
                            url=url, source_url=url, confidence="high")
            if ev:
                events.append(ev)

    note = f"exclude_titles dropped {excluded} product(s)" if excluded else None
    if not events:
        return FetchResult(note=f"Squarespace store: no dated upcoming sessions "
                           f"({len(items)} products)" + (f"; {note}" if note else ""))
    soonest = min(events, key=lambda e: (e["date"], e["time"] or ""))
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"Upcoming: {soonest['title'][:120]} ({len(events)} sessions listed)",
        "where": base.split("/")[2],
        "source_url": base,
        "confidence": "high",
    })
