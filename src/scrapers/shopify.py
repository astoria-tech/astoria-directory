"""Shopify collection fetcher, for a shop that lists its events as products in a
collection ("Upcoming Events") with the date typed into the product's title or
description. `/collections/<handle>/products.json` returns the products as JSON;
each product's date is read with `sessions.find_sessions`, DESCRIPTION first (the
fuller sentence: "Saturday December 19th, 2026 at 5pm"), then the title ("Photos
with The Grinch <br /> Saturday Dec 12 <br /> 1p-4p"). A product yields one event,
its first readable future session; past ones are dropped, so a shop that leaves
last month's event in the collection is fine.

Some Shopify stores answer a non-browser client with HTTP 429 "local_rate_limited"
on every request (Chateau le Woof does, from the first hit). When the plain request
fails, the same JSON URL is loaded in headless Chromium, which the store serves.

Config: {"type": "shopify", "url": "<collection url>", "exclude_titles"?: [...]}
Sources first wired: Chateau le Woof (2026-12-19)."""
import html as htmllib
import json
import re
from datetime import date

from .normalize import FetchResult, called_off, make_event
from .sessions import find_sessions

_TAGS = re.compile(r"<[^>]+>")


def _plain(s):
    return " ".join(htmllib.unescape(_TAGS.sub(" ", s or "")).split())


def _products(url, http):
    """(products, via) — plain HTTP first, headless Chromium when the store refuses it."""
    try:
        return http.get_json(url).get("products") or [], "http"
    except Exception:  # noqa: BLE001 — 429/403 bot wall: retry as a browser
        from bs4 import BeautifulSoup

        from .headless import render_html
        page = render_html(url, scroll=0)
        body = BeautifulSoup(page, "lxml").get_text()
        return json.loads(body).get("products") or [], "headless"


def fetch(source, http):
    cfg = source["fetch"]
    coll = cfg["url"].split("?")[0].rstrip("/")
    products, via = _products(coll + "/products.json?limit=250", http)
    shop = "/".join(coll.split("/")[:3])
    exclude = [t.lower() for t in (cfg.get("exclude_titles") or ())]
    today = date.today()
    iso_today = today.isoformat()

    events, undated, excluded = [], 0, 0
    for p in products:
        title_raw = p.get("title") or ""
        # the display title is the part before the first <br>; the rest is the date line
        title = _plain(re.split(r"<br\s*/?>", title_raw, maxsplit=1)[0])
        if not title or called_off(title):
            continue
        if exclude and any(t in title.lower() for t in exclude):
            excluded += 1
            continue
        found = (find_sessions(_plain(p.get("body_html")), today)
                 + find_sessions(_plain(title_raw), today))
        future = [s for s in found if s[0] >= iso_today]
        if not future:
            undated += 1
            continue
        # prefer a session that states a time (the description's full sentence)
        day, start, end = next((s for s in future if s[1]), future[0])
        url = f"{shop}/products/{p.get('handle')}"
        ev = make_event(source, title=title, date_=day, time=start, end=end,
                        url=url, source_url=url, confidence="high")
        if ev:
            events.append(ev)

    note = (f"{len(products)} products via {via}; {undated} without a future date"
            + (f"; exclude_titles dropped {excluded}" if excluded else ""))
    if not events:
        return FetchResult(note="Shopify collection: no upcoming dated events (" + note + ")")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"Upcoming: {soonest['title'][:120]}",
        "where": shop.split("/")[2],
        "source_url": cfg["url"],
        "confidence": "high",
    })
