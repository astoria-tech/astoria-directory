"""Regression check for the FullCalendar fetcher (scrapers/fullcalendar.py).
Run standalone (no pytest):  .venv/bin/python tests/test_fullcalendar.py

Offline: the headless render is stubbed with a fixture shaped like QED Astoria's
calendar (a `td[data-date]` per day, an `a.fc-event` per event, "7:30p Title").

What it guards is `exclude_titles`. QED lists its room rentals on the public
calendar as "Private event", every one linked to the same placeholder product
page with a different time, and six of them reached the calendar (2026-11-14).

And per-occurrence links/times (curate 2026-11-28). The fixture
tests/fixtures/fullcalendar_qed_2026-11-28.html is QED's real month grid. Its
recurring shows carry `?event=<venue-local ISO>`; the fetcher used to strip it, so
every night pointed at one dateless "Choose date/time" page, and it keyed on
(date, title), so the 9:15p open mic was dropped behind the 6p one.
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers import fullcalendar, headless

HTML = """<table>
<tr>
 <td data-date="2026-12-11">
  <a class="fc-event" href="/products/indivisible-western-queens-meeting?v=1">7:45p Private event</a>
  <a class="fc-event" href="/products/how-stupid-are-we?variant=9">7:30p How Stupid Are We?!</a>
 </td>
 <td data-date="2026-12-12">
  <a class="fc-event" href="/products/indivisible-western-queens-meeting">10a PRIVATE EVENT</a>
 </td>
</tr>
</table>"""

EMPTY_AFTER_EXCLUDE = """<table><tr><td data-date="2026-12-12">
  <a class="fc-event" href="/products/x">10a Private event</a></td></tr></table>"""


FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                       "fullcalendar_qed_2026-11-28.html")

# A render in a non-venue timezone (UTC here): the 11p Dec 5 open mic is drawn as
# "4a" in the Dec 6 cell. The ?event= stamp still says what the venue said.
SHIFTED = """<table><tr><td data-date="2026-12-06">
  <a class="fc-event" href="http://qedastoria.com/products/open-mic-free-monday-mic?event=2026-12-05T23:00:00&variant=7"><div class="fc-event-time">4a</div><div class="fc-event-title">Open Mic</div></a>
  <a class="fc-event" href="http://qedastoria.com/products/peter-and-peng?variant=3"><div class="fc-event-time">7p</div><div class="fc-event-title">Peter and Peng</div></a>
</td></tr></table>"""


def check(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    return 0 if ok else 1


def run(html, fetch_cfg):
    headless.render_html = lambda *a, **k: html
    src = {"name": "Q.E.D. Astoria", "url": "https://qedastoria.com/",
           "fetch": {"type": "fullcalendar", "url": "https://qedastoria.com/apps/events/calendar",
                     **fetch_cfg}}
    return fullcalendar.fetch(src, http=None)


def main():
    failed = 0

    res = run(HTML, {})
    failed += check("without exclude_titles every listing is kept",
                    sorted(e["title"] for e in res.events)
                    == ["How Stupid Are We?!", "PRIVATE EVENT", "Private event"]
                    and res.note is None)

    t = {e["title"]: e for e in res.events}
    failed += check("time is parsed off the '7:30p' prefix",
                    t["How Stupid Are We?!"]["time"] == "19:30" and t["PRIVATE EVENT"]["time"] == "10:00")

    res = run(HTML, {"exclude_titles": ["private event"]})
    failed += check("exclude_titles drops matching listings (case-insensitive) and notes it",
                    [e["title"] for e in res.events] == ["How Stupid Are We?!"]
                    and "exclude_titles dropped 2" in (res.note or ""))

    res = run(EMPTY_AFTER_EXCLUDE, {"exclude_titles": ["private event"]})
    failed += check("a calendar emptied by exclude_titles says so in its note",
                    not res.events and "exclude_titles dropped 1" in (res.note or ""))

    # --- the real QED month grid -------------------------------------------
    res = run(open(FIXTURE).read(), {"exclude_titles": ["private event"]})
    by = {(e["date"], e["time"], e["title"]): e for e in res.events}
    mic = "Open Mic (Free w/ $5 Bar Purchase!)"
    failed += check("real grid: 57 events parsed, the 2 'Private event' rentals dropped",
                    len(res.events) == 57 and "exclude_titles dropped 2" in (res.note or ""))
    failed += check("real grid: a second same-title showing on one night is kept (12/2 6p + 9:15p)",
                    ("2026-12-02", "18:00", mic) in by and ("2026-12-02", "21:15", mic) in by
                    and ("2026-12-03", "22:45", mic) in by)
    failed += check("real grid: recurring shows keep their ?event= occurrence link",
                    by[("2026-12-02", "21:15", mic)]["url"]
                    == "http://qedastoria.com/products/open-mic-free-monday-mic?event=2026-12-02T21:15:00"
                    and by[("2026-12-02", "21:15", mic)]["source_url"]
                    == by[("2026-12-02", "21:15", mic)]["url"])
    failed += check("real grid: every ?event= occurrence has its own url (no shared links)",
                    max(Counter(e["url"] for e in res.events if "?event=" in e["url"]).values()) == 1)
    failed += check("real grid: every ?event= stamp agrees with the event's date and time",
                    all(e["url"].split("?event=")[1][:16] == f'{e["date"]}T{e["time"]}'
                        for e in res.events if "?event=" in e["url"]))
    one_off = by.get(("2026-12-12", "21:30", "QED Presents (12/12 9:30)"))
    failed += check("real grid: a one-off product (no ?event=) keeps its cell date + label time, bare url",
                    one_off is not None
                    and one_off["url"] == "http://qedastoria.com/products/qed-presents-12-11-9-30")

    # --- TZ-shifted render ------------------------------------------------
    res = run(SHIFTED, {})
    t = {e["title"]: e for e in res.events}
    failed += check("?event= stamp beats a TZ-shifted cell/label (Dec 6 4a -> Dec 5 23:00)",
                    (t["Open Mic"]["date"], t["Open Mic"]["time"]) == ("2026-12-05", "23:00"))
    failed += check("other query params are dropped, event= kept",
                    t["Open Mic"]["url"].endswith("open-mic-free-monday-mic?event=2026-12-05T23:00:00")
                    and t["Peter and Peng"]["url"] == "http://qedastoria.com/products/peter-and-peng")

    print("\n" + ("all fullcalendar tests passed" if not failed else f"{failed} FAILED"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
