"""Build a subscribable iCalendar (.ics) feed from the published events.

The site consumes iCal from venues; this closes the loop by *producing* one, so a
neighbor can subscribe to the whole Astoria calendar in Apple/Google/Outlook.
Dated events become one-off VEVENTs; recurring rules become VEVENTs with an RRULE.
Times are floating local (America/New_York) — right for a neighborhood calendar.
"""
import hashlib
from datetime import date, datetime, timedelta

from icalendar import Calendar, Event

from scrapers.util import strip_xml_invalid as _strip_controls

_DOW = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
_ICALDAY = {"Mon": "MO", "Tue": "TU", "Wed": "WE", "Thu": "TH", "Fri": "FR", "Sat": "SA", "Sun": "SU"}


def _next_weekday(d, dow):
    return d + timedelta(days=(dow - d.weekday()) % 7)


def _uid(*parts):
    return hashlib.md5("|".join(str(p) for p in parts).encode()).hexdigest() + "@calendar.astoria.app"


def build_ics(events, today):
    cal = Calendar()
    cal.add("prodid", "-//Astoria Community Calendar//calendar.astoria.app//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", "Astoria Community Calendar")
    cal.add("x-wr-caldesc", "Gatherings, groups, and goings-on around Astoria, Queens.")

    for ev in events:
        title = _strip_controls(ev.get("title")).strip()
        if not title:
            continue
        time = ev.get("time")
        rec = ev.get("recurring")

        def start_on(d):
            if time:
                h, m = map(int, time.split(":"))
                return datetime(d.year, d.month, d.day, h, m)
            return d

        ve = Event()
        if rec and rec.get("byday") in _DOW:
            ve.add("dtstart", start_on(_next_weekday(today, _DOW[rec["byday"]])))
            freq = rec.get("freq", "weekly").upper()
            byday = _ICALDAY[rec["byday"]]
            if freq == "MONTHLY" and rec.get("nth"):
                byday = f"{rec['nth']}{byday}"
            ve.add("rrule", {"freq": freq, "byday": byday})
            uid = _uid(title, ev.get("community"), rec.get("byday"))
        elif ev.get("date"):
            y, mo, da = map(int, ev["date"].split("-"))
            ve.add("dtstart", start_on(date(y, mo, da)))
            uid = _uid(title, ev.get("community"), ev["date"])
        else:
            continue

        if time:
            end = ev.get("end")
            if end:
                # Real end time when a source published one; roll to the next day
                # if it's not after the start (a show that runs past midnight).
                eh, em = map(int, end.split(":"))
                dtstart = ve.decoded("dtstart")
                dtend = datetime(dtstart.year, dtstart.month, dtstart.day, eh, em)
                if dtend <= dtstart:
                    dtend += timedelta(days=1)
                ve.add("dtend", dtend)
            else:
                ve.add("dtend", ve.decoded("dtstart") + timedelta(hours=2))
        ve.add("summary", title)
        loc = _strip_controls(ev.get("location") or ev.get("community"))
        if loc:
            ve.add("location", loc)
        url = _strip_controls(ev.get("url") or ev.get("source_url"))
        if url:
            ve.add("url", url)
        desc = " — ".join(p for p in (_strip_controls(ev.get("community")), url) if p)
        if desc:
            ve.add("description", desc)
        ve.add("uid", uid)
        cal.add_component(ve)

    return cal.to_ical()
