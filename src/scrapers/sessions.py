"""Dated class sessions written as shop text, for venues that sell workshops as
store products (Squarespace Commerce, Shopify, Tilda) rather than through an events
app. The date lives in a product's variant name, title or description, in whatever
shape the shopkeeper typed:

    "Sat 12/5 4:30pm-6:30pm"            (Home Ec NYC variant)
    "Sat 12/19/26 12:00pm-5:00pm"       (Home Ec NYC variant, with a year)
    "🗓️ Sunday, December 20th 3:30pm-6:30pm"   (Home Ec NYC description)
    "Saturday December 19th, 2026 at 5pm"      (Chateau le Woof description)
    "Saturday Dec 12 1p-4p"                     (Chateau le Woof title)
    "Fri Jan 8, 2027, 7:00 PM"                  (Mosaic of Ideas date option)

`find_sessions(text)` returns every (date 'YYYY-MM-DD', start 'HH:MM' | None,
end 'HH:MM' | None) it can read. A YEAR-LESS date is the main hazard: a shop
leaves last month's sold-out "Wed 11/4" in its variant list, and naive year
inference would publish it as 2027-11-04. So a year-less date is resolved to the
nearest of last year / this year / next year, and is THROWN AWAY when the text also
names a weekday that doesn't match (11/4/2027 is a Thursday, not a Wednesday). The
caller drops past dates."""
import re
from datetime import date

from .normalize import clock_range

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_WD = r"(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?"
_WD_IDX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}

_NUMERIC = re.compile(rf"(?:\b{_WD},?\s+)?(?<![\d/])(\d{{1,2}})/(\d{{1,2}})(?:/(\d{{2,4}}))?(?![\d/])", re.I)
_NAMED = re.compile(
    rf"(?:\b{_WD},?\s+)?\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
    rf"(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", re.I)
# "1p-4p" / "5p" -> "1pm-4pm" / "5pm" so the shared clock parser reads them
_SHORT_MER = re.compile(r"(\d)\s*([ap])(?![a-z.])", re.I)


def _resolve(month, day, year, weekday, today):
    if year:
        year = int(year)
        if year < 100:
            year += 2000
        cands = [year]
    else:
        cands = [today.year - 1, today.year, today.year + 1]
    best = None
    for y in cands:
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if weekday and d.weekday() != _WD_IDX[weekday[:3].lower()]:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    return best


def find_sessions(text, today=None):
    """Every dated session in `text`, in order, as (date, start, end)."""
    today = today or date.today()
    text = _SHORT_MER.sub(r"\1\2m", " ".join((text or "").split()))
    hits = []
    for m in _NUMERIC.finditer(text):
        hits.append((m.start(), m.end(), int(m.group(2)), int(m.group(3)), m.group(4),
                     m.group(1)))
    for m in _NAMED.finditer(text):
        hits.append((m.start(), m.end(), _MONTHS[m.group(2).lower()[:3]], int(m.group(3)),
                     m.group(4), m.group(1)))
    hits.sort()
    out = []
    for i, (_s, e, month, day, year, wd) in enumerate(hits):
        if not 1 <= month <= 12 or not 1 <= day <= 31:
            continue
        d = _resolve(month, day, year, wd, today)
        if not d:
            continue
        # the clock belongs to THIS date: read only up to the next date in the text
        nxt = hits[i + 1][0] if i + 1 < len(hits) else len(text)
        start, end, _ = clock_range(text[e:min(nxt, e + 40)])
        if start == "00:00":
            start = None
        out.append((d.isoformat(), start, end if start else None))
    return out
