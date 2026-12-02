"""FullCalendar fetcher — for sites whose event calendar is the (very common)
FullCalendar JS widget (e.g. QED Astoria's Shopify events app). Renders the page
headlessly, then reads the calendar's own DOM: each day is a `td[data-date]` cell
and each event an `a.fc-event` whose text is a compact "7:30p Title".

Renders one month (whatever the widget loads by default). Reusable across any
FullCalendar site by pointing `fetch.url` at the calendar page.

Optional `fetch.exclude_titles` (case-insensitive substrings) drops listings that
aren't public events, mirroring the meetup/rendered/squarespace fetchers. QED
shows its room rentals on the same calendar as "Private event", every one linked
to the same placeholder product page; those aren't anything a visitor can attend.

Per-occurrence links. QED's ticketing app (Evey) sells a recurring show from ONE
product page and tells occurrences apart with `?event=<venue-local ISO start>`
(`/products/open-mic-free-monday-mic?event=2026-12-02T21:15:00`). That param is
kept on the event's url: the bare product page says only "Choose date/time", so
stripping it sent every occurrence to one dateless page and made each night's
time look wrong against it (curate 2026-11-28). Other query params (`variant=`)
are still dropped.

When the param is present it is also the date/time we trust. The widget renders
`start` (UTC in the feed) in the BROWSER's timezone, so a render with a non-venue
TZ shifts the "7:30p" label and can push a late show into the next day's cell;
the param is the venue's own wall-clock time and doesn't move.

Same title, same night, different times are separate showings (QED runs a 6p
and a 9:15p open mic), so de-duplication keys on the time as well."""
import re
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from .normalize import FetchResult, make_event

# "7:30p" / "6p" / "10a" / "12p" -> "HH:MM"
_TIME = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap])m?\b", re.IGNORECASE)


def _split_time_title(text):
    """'7:30p How Stupid Are We?!' -> ('19:30', 'How Stupid Are We?!')."""
    text = " ".join(text.split())
    m = _TIME.match(text)
    if not m:
        return None, text
    hour = int(m.group(1)) % 12
    if m.group(3).lower() == "p":
        hour += 12
    time = f"{hour:02d}:{int(m.group(2) or 0):02d}"
    return time, text[m.end():].strip(" -–·")


_EVENT_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})")


def _occurrence(href):
    """Split an event href into (url, date, time). The url keeps only the
    per-occurrence `event` query param; date/time come from that param when it is
    a 'YYYY-MM-DDTHH:MM[:SS]' stamp, else (url, None, None)."""
    parts = urlsplit(href)
    stamp = (parse_qs(parts.query).get("event") or [""])[0]
    m = _EVENT_ISO.match(stamp)
    query = urlencode({"event": stamp}, safe=":") if stamp else ""
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
    if not m:
        return url, None, None
    return url, m.group(1), f"{m.group(2)}:{m.group(3)}"


def fetch(source, http):
    from .headless import render_html
    # The calendar grid (td[data-date]) paints before its events AJAX in, so
    # without waiting we can capture 42 empty day cells. Wait for real event
    # anchors to populate first (the render falls through after its poll if none
    # appear, so a genuinely event-less month still returns rather than hanging).
    html = render_html(source["fetch"]["url"], wait_for="a.fc-event", min_count=1)
    soup = BeautifulSoup(html, "lxml")
    exclude = [t.lower() for t in (source["fetch"].get("exclude_titles") or ())]

    seen, events, excluded = set(), [], 0
    for cell in soup.select("td[data-date]"):
        date = cell.get("data-date")
        if not re.match(r"\d{4}-\d{2}-\d{2}$", date or ""):
            continue
        for a in cell.select("a.fc-event, a[href*='/products/'], a[href*='/event']"):
            time, title = _split_time_title(a.get_text(" ", strip=True))
            href, p_date, p_time = _occurrence(a.get("href") or "")
            ev_date, time = (p_date, p_time) if p_date else (date, time)
            key = (ev_date, time, title.lower())
            if not title or key in seen:
                continue
            seen.add(key)
            if exclude and any(t in title.lower() for t in exclude):
                excluded += 1
                continue
            ev = make_event(source, title=title, date_=ev_date, time=time,
                            url=href or source.get("url"),
                            location=source.get("name"),
                            source_url=href or source["fetch"]["url"],
                            confidence="high")
            if ev:
                events.append(ev)

    note = f"exclude_titles dropped {excluded} listing(s)" if excluded else None
    if not events:
        n_cells = len(soup.select("td[data-date]"))
        return FetchResult(note=note or f"FullCalendar rendered but no events parsed "
                           f"({n_cells} day cells found)")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events on the calendar",
        "where": source["fetch"]["url"].split("/")[2],
        "source_url": source["fetch"]["url"],
        "confidence": "high",
    })
