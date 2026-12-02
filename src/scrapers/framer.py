"""Framer (and similar no-code) HTML fetcher.

No-code site builders (Framer, Wix, Webflow) statically render their content into
the page but expose no iCal/JSON-LD/RSS feed. So instead of consuming a clean
feed, we parse the rendered HTML: find elements whose text leads with a
"<Month> <Day>, <time>" stamp and pull the event off it. The year isn't printed
on these calendars, so we infer it (a month earlier than today rolls to next year).

This is inherently more brittle than a feed — a site redesign can move the markup
out from under it — so reserve it for high-value venues and expect occasional
upkeep."""
import datetime
import re

from bs4 import BeautifulSoup

from .normalize import FetchResult, make_event

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

# "June 3, 7-8pm<Title>"  /  "June 6, 8:30am-1pm<Title>"  /  "Jun 8, 6:30-9:30pm<Title>"
# The day may carry an ordinal suffix ("July 18th, 5:30-9pm<Title>").
EVENT_RE = re.compile(
    r"^(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+"
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s*"
    r"(?P<time>\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*[-–]\s*\d{1,2}(?::\d{2})?\s*(?:am|pm))"
    r"\s*(?P<title>[A-Z][^\n]{2,70})$",
    re.IGNORECASE)


def _resolve_year(month, day, today):
    """Pick the year for a printed month/day: this year, unless that date is well
    in the past, in which case it's next year."""
    for year in (today.year, today.year + 1):
        try:
            d = datetime.date(year, month, day)
        except ValueError:
            continue
        if d >= today - datetime.timedelta(days=14):
            return d
    return None


def _start_time(timerange):
    """'7-8pm' -> '19:00', '8:30am-1pm' -> '08:30', '6:30-9:30pm' -> '18:30'."""
    start, end = re.split(r"[-–]", timerange, maxsplit=1)
    start, end = start.strip(), end.strip()
    if not re.search(r"[ap]m", start, re.IGNORECASE):  # borrow am/pm from the end
        m = re.search(r"([ap]m)", end, re.IGNORECASE)
        if m:
            start += m.group(1)
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*([ap]m)?", start, re.IGNORECASE)
    if not m:
        return None
    hour = int(m.group(1)) % 12
    if (m.group(3) or "").lower() == "pm":
        hour += 12
    return f"{hour:02d}:{int(m.group(2) or 0):02d}"


def fetch(source, http):
    html = http.get_text(source["fetch"]["url"])
    soup = BeautifulSoup(html, "lxml")
    today = datetime.date.today()

    seen, events = set(), []
    for el in soup.find_all(["div", "p", "span", "li", "a"]):
        text = " ".join(el.get_text(" ", strip=True).split())
        m = EVENT_RE.match(text)
        if not m:
            continue
        title = m.group("title").strip(" -–·")
        # skip venue-status markers that aren't public events
        if re.search(r"private event|closed|sold out|cancel", title, re.IGNORECASE):
            continue
        d = _resolve_year(MONTHS[m.group("mon").lower()[:3]], int(m.group("day")), today)
        if not d or not title:
            continue
        key = (d.isoformat(), title.lower())
        if key in seen:
            continue
        seen.add(key)
        ev = make_event(
            source,
            title=title,
            date_=d,
            time=_start_time(m.group("time")),
            url=source["fetch"]["url"],
            location=source.get("name"),
            source_url=source["fetch"]["url"],
            confidence="medium",  # parsed from rendered HTML, not a feed
        )
        if ev:
            events.append(ev)

    if not events:
        n_blocks = sum(1 for el in soup.find_all(["div", "p", "span", "li", "a"])
                       if EVENT_RE.match(" ".join(el.get_text(" ", strip=True).split())))
        return FetchResult(note=f"no events parsed ({n_blocks} date-blocks matched the "
                           "regex; page layout may have changed)")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events on the calendar",
        "where": source["fetch"]["url"].split("/")[2],
        "source_url": source["fetch"]["url"],
        "confidence": "medium",
    })
