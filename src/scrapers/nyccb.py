"""NYC community-board calendar fetcher (nyc.gov/site/<board>/calendar).

A community board publishes its year of meetings as a hand-maintained HTML page:
an `<h3>` per section, then `<p>` blocks of `<br/>`-separated dates. There's no
feed, no JSON-LD and no widget — which is why this source sat on `type: manual`
with a curated recurrence rule for months. That rule is the bug this module
replaces.

**Never infer the date from the prose.** Queens CB1's page says the board meets
"the third Tuesday of each month", and for nine of the ten dates it publishes
that's true. September 2026 is not: the board meets Tuesday the 22nd — the
FOURTH — at 6:00 PM rather than the usual 6:30. Boards shift meetings around
holidays, elections and room bookings constantly, and the prose never gets
updated when they do. The published list is the only thing that's true, so we
parse the list and treat the prose as decoration. See tests/test_nyccb.py.

Config: {type: "nyccb", url: "<the calendar page>", venue: "<full-board venue>"}.
`venue` is curated rather than scraped because the page states it only in prose
("occur at the Astoria World Manor now known as The Marquee at Astoria 25-22
Astoria Boulevard"), which is not an address a geocoder can take. Committee
meetings get NO location at all — the page never says where they sit, and
emitting a wrong one would block the curation layer (`resolve_locations` only
stamps a community's curated venue onto events that scraped without one).

Three quirks of hand-maintained HTML this handles, all of them live on the page
right now:
  * a CANCELLED meeting is struck through (`<span style="text-decoration:
    line-through;">`), not removed — so struck dates must be dropped;
  * an EMPTY strikethrough wrapping just a `<br/>` is left behind as an editing
    scar mid-list, so strike handling has to preserve the line break or two
    dates fuse into one unparseable line;
  * "(HS)" (holiday scheduling) is glued onto a date's text.

The page prints a weekday next to most dates. We publish the DATE, never the
weekday — but a disagreement between the two means the page has a typo, so
`weekday_mismatches` surfaces it in the fetch note instead of silently picking
one. That's the same failure mode, one layer up, as the rule this replaced.
"""
import datetime
import html as htmllib
import re

from .normalize import FetchResult, make_event, parse_time

# The description block shares `<h3>` with the nyc.gov "Programs & Initiatives"
# boilerplate further down every page, so the scan is bounded to the calendar.
_START = re.compile(r"<h3[^>]*>\s*Full Board", re.I)
_END_MARKERS = ("(HS) Holiday Scheduling", "Programs &amp; Initiatives",
                "<!--ls:end[")

_COMMITTEE_HEADER = re.compile(r"committee\s+meetings", re.I)
_FULL_BOARD_HEADER = re.compile(r"full\s+board", re.I)

_STRIKE = re.compile(
    r"<(span|s|strike|del)\b[^>]*?(?:text-decoration\s*:\s*line-through|>)"
    r".*?</\1>", re.I | re.S)
_STRIKE_STYLED = re.compile(
    r"<(span|s|strike|del)\b[^>]*>(.*?)</\1>", re.I | re.S)
_LINE_BREAK = re.compile(r"<br\s*/?>|</p>|</div>|</h3>|<p\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_H3_SPLIT = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)

_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")
_DATE = re.compile(
    r"(?:(?P<wd>Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s*,?\s*)?"
    r"(?P<mon>" + "|".join(_MONTHS) + r")\s+(?P<day>\d{1,2})\s*,?\s*(?P<year>\d{4})",
    re.I)
_TIME = re.compile(r"\d{1,2}(?::\d{2})?\s*[APap]\.?\s?[Mm]\.?")

DEFAULT_TIME = "18:30"  # boards state a house start time; a date may override it


def _text_lines(fragment):
    """HTML fragment -> one text line per `<br/>`-separated entry, with struck
    content removed. A strike is replaced by a line BREAK rather than deleted:
    the page carries an empty `<span style="line-through"><br/></span>` between
    two live dates, and dropping it outright fuses them into one bad line."""
    fragment = _STRIKE_STYLED.sub(
        lambda m: "<br/>" if "line-through" in m.group(0).lower() else m.group(2),
        fragment)
    fragment = _LINE_BREAK.sub("\n", fragment)
    fragment = _TAG.sub("", fragment)
    text = htmllib.unescape(fragment).replace("\xa0", " ")
    return [ln.strip() for ln in text.split("\n") if ln.strip()]


def _sections(page):
    """The calendar region of the page as [(heading, body_html), ...] in document
    order. Returns [] when the Full Board heading isn't there at all (the page
    was redesigned) so the caller can report parser rot rather than 0 events."""
    start = _START.search(page)
    if not start:
        return []
    end = len(page)
    for marker in _END_MARKERS:
        at = page.find(marker, start.start())
        if at != -1:
            end = min(end, at)
    region = page[start.start():end]

    out = []
    heads = list(_H3_SPLIT.finditer(region))
    for i, h in enumerate(heads):
        body_end = heads[i + 1].start() if i + 1 < len(heads) else len(region)
        heading = " ".join(_text_lines(h.group(1))) or ""
        out.append((heading, region[h.end():body_end]))
    return out


def _rows(page):
    """Every published meeting on the page as dicts:
    {section, committee, date, time, printed_weekday}. Struck-through
    (CANCELLED) entries are dropped here — they never reach the caller."""
    rows, in_committees = [], False
    for heading, body in _sections(page):
        if _FULL_BOARD_HEADER.search(heading):
            section, committee = "board", None
        elif _COMMITTEE_HEADER.search(heading):
            in_committees = True          # a header, not a committee itself
            continue
        elif in_committees:
            section, committee = "committee", heading.strip()
        else:
            continue

        for line in _text_lines(body):
            m = _DATE.search(line)
            if not m:
                continue
            try:
                day = datetime.date(int(m.group("year")),
                                    _MONTHS.index(m.group("mon").title()) + 1,
                                    int(m.group("day")))
            except ValueError:            # e.g. "February 30" — a page typo
                continue
            tail = line[m.end():]
            t = _TIME.search(tail)
            rows.append({
                "section": section,
                "committee": committee,
                "date": day.isoformat(),
                "time": (parse_time(t.group(0)) if t else None) or DEFAULT_TIME,
                "printed_weekday": (m.group("wd") or "").title() or None,
            })
    return rows


def weekday_mismatches(page):
    """Dates whose printed weekday contradicts the date itself — i.e. the page
    has a typo and we can't tell which half was meant. Surfaced in the fetch
    note; we still publish the date, since that's what the board printed."""
    bad = []
    for r in _rows(page):
        printed = r["printed_weekday"]
        if not printed:
            continue
        actual = datetime.date.fromisoformat(r["date"]).strftime("%A")
        if printed != actual:
            bad.append(f"{r['committee'] or 'Full Board'} {r['date']}: page says "
                       f"{printed}, that date is a {actual}")
    return bad


def _title(community, row):
    if row["section"] == "board":
        return f"{community} — Full Board Meeting"
    name = row["committee"]
    if not re.search(r"committee\s*$", name, re.I):
        name = f"{name} Committee"
    return f"{community} — {name}"


def fetch(source, http):
    cfg = source["fetch"]
    url = cfg.get("url") or source.get("url")
    venue = cfg.get("venue")
    community = source.get("_community") or source.get("name")

    page = http.get_text(url)
    if not _sections(page):
        return FetchResult(note="no 'Full Board' heading on the calendar page — "
                                "layout changed or the page moved")

    events, seen = [], set()
    for row in _rows(page):
        # Only the full board has a known room; committees are left unlocated so
        # the curated venue (if any) can win downstream.
        ev = make_event(
            source,
            title=_title(community, row),
            date_=row["date"],
            time=row["time"],
            url=url,
            location=venue if row["section"] == "board" else None,
            source_url=url,
            confidence="high",   # the board's own published schedule
        )
        if not ev:
            continue
        key = (ev["title"], ev["date"])
        if key in seen:
            continue
        seen.add(key)
        events.append(ev)

    if not events:
        return FetchResult(note="calendar headings found but no dates parsed — "
                                "the date format on the page changed")

    notes = []
    mismatches = weekday_mismatches(page)
    if mismatches:
        notes.append("weekday/date mismatch on the page — " + "; ".join(mismatches))

    today = datetime.date.today().isoformat()
    upcoming = [e for e in events if e["date"] >= today]
    soonest = min(upcoming or events, key=lambda e: e["date"])
    return FetchResult(
        events=events,
        last_activity={
            "date": soonest["date"],
            "summary": "Next: " + soonest["title"][:120],
            "where": "nyc.gov",
            "source_url": url,
            "confidence": "high",
        },
        note="; ".join(notes) or None,
    )
