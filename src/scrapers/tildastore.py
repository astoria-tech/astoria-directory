"""Tilda store fetcher, for a studio that sells its classes as Tilda single-product
blocks with a "Date" option ("Fri Jan 8, 2027, 7:00 PM",
"Sun Dec 20, 2026, 3:00-5:00 PM"). The options are filled in by Tilda's store
script, so the page is rendered headlessly; each block is a
`.js-store-single-product-info` holding a `.js-product-name` and its option
`<select>`s. Each block sits in a `#rec<id>` record, which is the per-class anchor
we link to (`<page>#rec<id>`).

Only option values that carry a CLOCK TIME become events. A Tilda studio also sells
self-guided drop-in visits as products whose date list is every weekend with no time
("Sat Jan 2, 2027") and a separate arrival-time option. Those are open studio hours,
not events, and the missing time is what tells them apart. A drop-in that DOES
list a fixed slot ("Textured Art", every Saturday and Sunday at 6 PM) says so in its
description ("in a self-guided studio session"), so a block whose description says
"self-guided" is skipped too; otherwise it would fill every weekend for months.

Config: {"type": "tildastore", "url": "<page>", "exclude_titles"?: [...]}
Sources first wired: Mosaic of Ideas' /class-tickets (2026-12-19), as an `also`
alongside its Eventbrite organizer page."""
from datetime import date

from bs4 import BeautifulSoup

from .normalize import FetchResult, called_off, make_event
from .sessions import find_sessions


def fetch(source, http):
    from .headless import render_html
    cfg = source["fetch"]
    url = cfg["url"]
    soup = BeautifulSoup(render_html(url, wait_for=".js-product-name"), "lxml")
    exclude = [t.lower() for t in (cfg.get("exclude_titles") or ())]
    today = date.today()
    iso_today = today.isoformat()

    blocks = soup.select(".js-store-single-product-info")
    events, seen, untimed = [], set(), 0
    for info in blocks:
        name_el = info.select_one(".js-product-name")
        title = " ".join(name_el.get_text(" ", strip=True).split()) if name_el else ""
        if not title or called_off(title) or any(t in title.lower() for t in exclude):
            continue
        descr = info.select_one(".t744__descr, [field=descr]")
        if descr and "self-guided" in descr.get_text(" ", strip=True).lower():
            untimed += 1
            continue
        rec = info.find_parent(id=lambda v: bool(v) and v.startswith("rec"))
        link = f"{url.split('#')[0]}#{rec['id']}" if rec else url
        values = [o.get_text(" ", strip=True) for o in info.select("option")]
        timed = False
        for v in values:
            for day, start, end in find_sessions(v, today):
                if not start:
                    continue
                timed = True
                if day < iso_today or (day, start, title) in seen:
                    continue
                seen.add((day, start, title))
                ev = make_event(source, title=title, date_=day, time=start, end=end,
                                url=link, source_url=link, confidence="high")
                if ev:
                    events.append(ev)
        if not timed:
            untimed += 1

    note = (f"{len(blocks)} product blocks; {untimed} without timed dates "
            f"or self-guided (drop-in studio hours) skipped")
    if not events:
        return FetchResult(note="Tilda store: no upcoming timed sessions (" + note + ")")
    soonest = min(events, key=lambda e: (e["date"], e["time"] or ""))
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"Upcoming: {soonest['title'][:120]} ({len(events)} sessions listed)",
        "where": url.split("/")[2],
        "source_url": url,
        "confidence": "high",
    })
