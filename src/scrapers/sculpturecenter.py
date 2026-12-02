"""SculptureCenter events fetcher (sculpture-center.org, static HTML).

No feed, no iCal, no JSON-LD. The `/events/` page is server-rendered: an
"Upcoming" grid followed by an "Archive" grid of every past event since 2004.
A `rendered` pass can't parse it, because each card puts the date and the time
in ONE element ("Thu, Dec 10, 2026<br>6:30–8pm") and the joined text defeats
both the date and the time parser. Plain HTTP, no headless render.

We read only the Upcoming grid's `/events/<id>/<slug>` links, then each event's
own page:

    <h1 class="article__title">Pat Oleszko: Fool Disclosure Book Launch</h1>
    <h2 class="article__subtitle">Thu, Dec 10, 2026, 6:30&ndash;8pm</h2>
    <div class="article__infoline">SculptureCenter Lobby</div>

Location: an in-house event ("SculptureCenter Lobby", or no infoline) emits no
location so the community's curated `venue` pins it. SculptureCenter also runs
"Off-Site Program"s, mostly in Manhattan (The New School, Asia Art Archive in
America, MoMA). Those keep their address only when its ZIP is in the
neighborhood, and are otherwise dropped and counted in the note. Fail-closed:
an off-site address without a ZIP is dropped too.

Config: {"type": "sculpturecenter", "url": "https://www.sculpture-center.org/events/",
         "zips"?: [...]}
Test: .venv/bin/python tests/test_sculpturecenter.py (offline fixtures).
"""
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .eventbrite import NEIGHBORHOOD_ZIPS
from .normalize import FetchResult, called_off, clock_range, make_event, parse_date
from .rendered import absolutize_url

_EVENT_PATH = re.compile(r"^/events/\d+/")
_IN_HOUSE = re.compile(r"SculptureCenter|Purves", re.I)
_ZIP = re.compile(r"\b(\d{5})\b")


def upcoming_links(html, base):
    """Event links in the "Upcoming" grid only (the Archive grid is the past)."""
    soup = BeautifulSoup(html, "lxml")
    grid = None
    for h in soup.select("h2.grid__title"):
        if h.get_text(strip=True).lower() == "upcoming":
            grid = h.find_parent(class_="grid")
            break
    if grid is None:
        return None
    out = []
    for a in grid.select("a[href]"):
        href = absolutize_url(base, (a.get("href") or "").split("?")[0])
        if _EVENT_PATH.match(urlparse(href).path) and href not in out:
            out.append(href)
    return out


def parse_event(html, url, source, zips=NEIGHBORHOOD_ZIPS):
    """One event page -> (event | None, reason). reason is 'offsite', 'nodate'
    or None."""
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.select_one("h1.article__title")
    when = soup.select_one("h2.article__subtitle")
    if not h1 or not when:
        return None, "nodate"
    title = " ".join(h1.get_text(" ", strip=True).split())
    start, end, day_text = clock_range(" ".join(when.get_text(" ", strip=True).split()))
    date_ = parse_date(day_text)
    if not title or not date_ or called_off(title):
        return None, "nodate"

    info = soup.select_one(".article__infoline")
    place = ", ".join(s.strip() for s in info.stripped_strings) if info else ""
    location = None
    if place and not _IN_HOUSE.search(place):
        if not any(z in zips for z in _ZIP.findall(place)):
            return None, "offsite"
        location = place
    ev = make_event(source, title=title, date_=date_, time=start, end=end, url=url,
                    location=location, source_url=url, confidence="high")
    return ev, None if ev else "nodate"


def fetch(source, http):
    cfg = source["fetch"]
    list_url = cfg["url"]
    zips = set(cfg.get("zips") or NEIGHBORHOOD_ZIPS)
    urls = upcoming_links(http.get_text(list_url), list_url)
    if urls is None:
        return FetchResult(note="no 'Upcoming' grid on the events page "
                           "(site layout may have changed)")
    if not urls:
        return FetchResult(note="Upcoming grid is empty (nothing scheduled)")

    events, offsite, undated = [], 0, 0
    for url in urls:
        try:
            html = http.get_text(url)
        except Exception:  # noqa: BLE001 — one dead page shouldn't sink the run
            undated += 1
            continue
        ev, why = parse_event(html, url, source, zips)
        if ev:
            events.append(ev)
        elif why == "offsite":
            offsite += 1
        else:
            undated += 1

    bits = []
    if offsite:
        bits.append(f"dropped {offsite} off-site event(s) outside the neighborhood")
    if undated:
        bits.append(f"{undated} event page(s) without a readable date")
    note = "; ".join(bits) or None
    if not events:
        return FetchResult(note=note or f"{len(urls)} upcoming pages but none parsed")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events",
        "where": urlparse(list_url).netloc,
        "source_url": list_url,
        "confidence": "high",
    })
