"""Wix Bookings fetcher, for a Wix site that sells its classes as booking
"services" (`/service-page/<slug>`) instead of through the Wix Events app (that one
is `wixevents`). There is no feed and no list page to render, but the site's own
browser APIs answer plain HTTP once you hold the anonymous visitor token every Wix
page fetches first:

  1. GET  {site}/_api/v1/access-tokens -> apps[<Bookings app id>].instance
  2. POST {site}/_api/bookings/v2/services/query  (that token as `authorization`)
     -> every service: name, type (CLASS / COURSE / APPOINTMENT), hidden flag,
        its schedule id and its page slug.
  3. POST {site}/_api/calendar/v3/events/query  {fromLocalDate, timeZone,
     filter: appId}  -> every upcoming bookable SESSION, with venue-local
     start/end, its schedule id and a status.

A session becomes an event when its service is visible and of an allowed `types`
(default CLASS only: a COURSE is one enrolment across several evenings, the shape the
calendar deliberately leaves out, and an APPOINTMENT is private). Cancelled sessions
are dropped. Each links to its service page.

Config: {"type": "wixbookings", "url": "<site root>", "types"?: ["CLASS"]}
Sources first wired: Astoria Art Center (2026-12-19), whose craft workshops (the
Dec 20 wooden-ornament class) were invisible while the card was `manual`."""
from datetime import datetime, timedelta
from urllib.parse import urljoin

from .normalize import FetchResult, called_off, make_event, parse_time

BOOKINGS_APP = "13d21c63-b5ec-5912-8397-c3a5ddb27a97"
WINDOW_DAYS = 75          # a little past the refresh's ~10-week window
MAX_PAGES = 10


def _token(http, site):
    resp = http.get_response(urljoin(site, "/_api/v1/access-tokens"),
                             accept="application/json")
    resp.raise_for_status()
    apps = resp.json().get("apps") or {}
    inst = (apps.get(BOOKINGS_APP) or {}).get("instance")
    if not inst:
        raise ValueError("no Wix Bookings app on this site (access-tokens has no instance)")
    return inst


def _services(http, site, headers):
    body = {"query": {"filter": {"appId": BOOKINGS_APP}, "paging": {"limit": 100}}}
    data = http.post_body_json(urljoin(site, "/_api/bookings/v2/services/query"),
                               body, headers=headers)
    out = {}
    for sv in data.get("services") or []:
        sid = (sv.get("schedule") or {}).get("id")
        if sid:
            out[sid] = sv
    return out


def _sessions(http, site, headers):
    now = datetime.now()
    body = {"fromLocalDate": now.strftime("%Y-%m-%dT%H:%M:%S"),
            "toLocalDate": (now + timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "America/New_York",
            "query": {"cursorPaging": {"limit": 100},
                      "filter": {"$and": [{"appId": BOOKINGS_APP}]}}}
    url = urljoin(site, "/_api/calendar/v3/events/query")
    out = []
    for _ in range(MAX_PAGES):
        data = http.post_body_json(url, body, headers=headers)
        out += data.get("events") or []
        meta = data.get("pagingMetadata") or {}
        nxt = (meta.get("cursors") or {}).get("next")
        if not (meta.get("hasNext") and nxt):
            break
        body = {"query": {"cursorPaging": {"limit": 100, "cursor": nxt}}}
    return out


def _local(ev, key):
    return ((ev.get(key) or {}).get("localDate") or "")


def fetch(source, http):
    cfg = source["fetch"]
    site = cfg["url"]
    types = {t.upper() for t in (cfg.get("types") or ["CLASS"])}
    headers = {"authorization": _token(http, site)}
    services = _services(http, site, headers)
    sessions = _sessions(http, site, headers)

    events, skipped = [], 0
    for s in sessions:
        sv = services.get(s.get("scheduleId"))
        if (not sv or sv.get("hidden") or (sv.get("type") or "").upper() not in types
                or (s.get("status") or "").upper() == "CANCELLED"):
            skipped += 1
            continue
        title = (s.get("title") or sv.get("name") or "").strip()
        start = _local(s, "start")
        if not title or not start or called_off(title):
            continue
        slug = (sv.get("mainSlug") or {}).get("name")
        url = urljoin(site, f"/service-page/{slug}") if slug else site
        ev = make_event(source, title=title, date_=start[:10],
                        time=parse_time(datetime.fromisoformat(start)),
                        end=(parse_time(datetime.fromisoformat(_local(s, "end")))
                             if _local(s, "end") else None),
                        url=url, source_url=url, confidence="high")
        if ev:
            events.append(ev)

    note = (f"skipped {skipped} session(s) of hidden, cancelled or non-{'/'.join(sorted(types))} "
            f"services") if skipped else None
    if not events:
        return FetchResult(note=f"Wix Bookings: no upcoming public sessions "
                           f"({len(sessions)} sessions, {len(services)} services)"
                           + (f"; {note}" if note else ""))
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"Upcoming: {soonest['title'][:120]} ({len(events)} listed)",
        "where": site.split("/")[2],
        "source_url": site,
        "confidence": "high",
    })
