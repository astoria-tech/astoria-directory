"""MoMA PS1 events fetcher (momaps1.org, a server-rendered Rails CMS).

The site has no feed, no iCal and no JSON-LD, but it is plain HTML, so this is
the linkedjsonld list -> detail pattern with the site's own markup instead of
JSON-LD. No headless render.

List pages: `/en/programs?timeframe=upcoming` (every upcoming dated event, plus
exhibitions) and the `/en/calendar` landing page (today's entries, so an event
stays reachable on its own day after it drops out of "upcoming"). Only
`/en/events/<id>-<slug>` links are followed. `/en/programs/<id>` pages are
exhibitions and series with a run of dates and no single time: not events.
robots.txt disallows the calendar's `?day=` / `?month=` views, so we never
walk those, although they would be the obvious way in.

Each event page has a sidebar "Dates" section:

    <p>Feb 18, 7–11 p.m.</p>                                  (display text)
    <div class="visually-hidden">2027-02-18 07:00:00 -0500</div>   (start stamp)
    <div class="visually-hidden">2027-02-18 11:00:00 -0500</div>   (end stamp)

The DATE comes from the stamp: the display text often omits the year. The TIME
comes from the display text, because the stamps' clock is hand-entered and is
sometimes wrong by twelve hours (School Nite, an evening series, is stamped
07:00). A date-only event is stamped and shown as "12:00 a.m.", which means no
time. The end stamp is used only when its start agrees with the display.

Location: every event so far is at PS1, so in-house events emit no location and
the community's curated `venue` pins them. An event whose "Location" section
names somewhere else is dropped and counted in the note (fail-closed: we can't
place it, and MoMA programs in Manhattan are not ours).

Config: {"type": "momaps1", "url": "<list url>", "urls"?: [<more list urls>]}.
Test: .venv/bin/python tests/test_momaps1.py (offline fixtures).
"""
import datetime
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .normalize import FetchResult, called_off, clock_range, make_event
from .rendered import absolutize_url
from .util import EASTERN

_EVENT_PATH = re.compile(r"^/en/events/\d+")
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})")
_AT_PS1 = re.compile(r"PS1|22-25 Jackson", re.I)


def _event_links(html, base):
    soup = BeautifulSoup(html, "lxml")
    out = []
    for a in soup.select("a[href]"):
        href = absolutize_url(base, (a.get("href") or "").split("?")[0].split("#")[0])
        if urlparse(href).netloc == urlparse(base).netloc and _EVENT_PATH.match(urlparse(href).path):
            out.append(href)
    return out


def _section(soup, heading):
    for sec in soup.select(".program-description-module__sidebar-section"):
        h = sec.find("h2")
        if h and h.get_text(" ", strip=True).lower() == heading:
            return sec
    return None


def _clean(node):
    return " ".join(node.get_text(" ", strip=True).split()) if node else ""


def _title(soup):
    """The page heading, made specific where the heading alone is generic:
    "Workshop" + subtitle "Family Artmaking" -> "Workshop: Family Artmaking";
    a School Nite page whose heading is just "School Nite" but whose og:title
    names the night's lineup -> "School Nite: Nourished by Time and Tromac".
    A long heading keeps its subtitle off ("Presented with The New York Review
    of Books" is a credit, not a name)."""
    h1 = _clean(soup.select_one("h1.primary-heading__title"))
    sub = _clean(soup.select_one(".primary-heading__subtitle"))
    og = soup.select_one('meta[property="og:title"]')
    og = re.sub(r"\s*-\s*MoMA PS1\s*$", "", og.get("content") or "").strip() if og else ""
    og = re.sub(r"\s+:", ":", og)
    if not h1:
        return og or None
    if sub:
        return f"{h1}: {sub}" if len(h1.split()) <= 2 else h1
    if og.lower().startswith(h1.lower()) and len(og) > len(h1):
        return og
    return h1


def parse_event(html, url, source):
    """One event page -> (event | None, reason). reason is 'offsite', 'nodate'
    or None."""
    soup = BeautifulSoup(html, "lxml")
    title = _title(soup)
    dates = _section(soup, "dates")
    if not title or not dates:
        return None, "nodate"
    stamps = [_STAMP.match(d.get_text(" ", strip=True))
              for d in dates.select(".visually-hidden")]
    stamps = [m for m in stamps if m]
    if not stamps:
        return None, "nodate"
    date_ = stamps[0].group(1)

    shown = dates.select_one(".type-small")
    start, end, _ = clock_range(shown.get_text(" ", strip=True) if shown else "")
    if start == "00:00":            # "12:00 a.m." = a date-only event
        start, end = None, None
    if start and not end and len(stamps) > 1:
        s, e = stamps[0], stamps[1]
        if f"{s.group(2)}:{s.group(3)}" == start and e.group(1) == date_:
            end = f"{e.group(2)}:{e.group(3)}"

    where = _section(soup, "location")
    if where:
        text = " ".join(where.get_text(" ", strip=True).split())
        if not _AT_PS1.search(text.replace("Location", "", 1)):
            return None, "offsite"

    if called_off(title):
        return None, "nodate"
    ev = make_event(source, title=title, date_=date_, time=start, end=end,
                    url=url, location=None, source_url=url, confidence="high")
    return ev, None if ev else "nodate"


def fetch(source, http):
    cfg = source["fetch"]
    lists = [cfg["url"]] + list(cfg.get("urls") or [])
    urls, seen = [], set()
    for list_url in lists:
        try:
            html = http.get_text(list_url)
        except Exception:  # noqa: BLE001 — the other list page may still answer
            continue
        for u in _event_links(html, list_url):
            if u not in seen:
                seen.add(u)
                urls.append(u)
    if not urls:
        return FetchResult(note="no /en/events/ links on the list pages "
                           "(site layout may have changed)")

    # The site nav links a past gala from every page; past events are noise.
    today = datetime.datetime.now(EASTERN).date().isoformat()
    events, offsite, undated = [], 0, 0
    for url in urls:
        try:
            html = http.get_text(url)
        except Exception:  # noqa: BLE001 — unpublished events 403; skip them
            undated += 1
            continue
        ev, why = parse_event(html, url, source)
        if ev:
            if ev["date"] >= today:
                events.append(ev)
        elif why == "offsite":
            offsite += 1
        else:
            undated += 1

    bits = []
    if offsite:
        bits.append(f"dropped {offsite} event(s) not at PS1")
    if undated:
        bits.append(f"{undated} event page(s) without a readable date")
    note = "; ".join(bits) or None
    if not events:
        return FetchResult(note=note or f"{len(urls)} event pages but none parsed")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events",
        "where": urlparse(cfg["url"]).netloc,
        "source_url": cfg["url"],
        "confidence": "high",
    })
