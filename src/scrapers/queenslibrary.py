"""Queens Public Library branch calendar (queenslibrary.org).

The library's calendar is a Solr search page behind an F5 bot wall: plain HTTP gets
"Request Rejected", so this renders headless. Each result card carries a full JSON
record in an inline script — `arrJsonData_cal['<jobID>'] = '{...}'` — with the
untruncated title, the detail-page path (`callUrl`), the delivery format, and
`all_times`, every scheduled session as {epoch: "Oct 22, 4:00pm - 4:45pm"}. One
record per PROGRAM, so a weekly storytime is one card with many sessions.

Paging: `/search/call?...&pageParam=N` returns page N (12 cards) of a branch filter
(`searchFilter=sm_pSsnVirtua:<branch id>`), the same call the site's "Load More"
button makes. We walk pages in ONE browser session until a page adds no new ids.

Config: `{"type": "queenslibrary", "branch": "91200000"}` (the branch's
`sm_pSsnVirtua` facet id, e.g. Broadway 91200000, Steinway 95600000, Long Island City
97300000, Hunters Point 97400000). Virtual/online sessions, staff-only records and
CANCELLED programs are skipped. Optional `exclude_titles` (case-insensitive
substrings) drops service programs that aren't events (ESOL classes, homework help,
one-on-one computer help): a branch runs dozens of those and they would bury its
storytimes and clubs. Events carry no location, so the source's `venue` (the branch
address) stamps them for the map.

STATUS (2026-11-28): BLOCKED, and it never worked. queenslibrary.org's WAF resets
the TCP connection for our identifying User-Agent on EVERY path, robots.txt
included (verified with plain HTTP: the same GET with a generic library UA gets
200, ours gets ECONNRESET). Before 2026-11-23 it served the WAF's "Request
Rejected" page instead, which has no `arrJsonData_cal` records, so all ~254
logged runs read "0 records" and were misreported as "no in-person programs".
robots.txt also Disallows `/search/`, the endpoint this fetcher pages through.
QPL publishes no API, iCal or RSS feed. Getting in would mean disguising who we
are, which we don't do, so a blocked or empty page is now reported as an ERROR
(`blocked_reason`) instead of a quiet empty result. The parser stays correct for
the day QPL allow-lists us or ships a feed.
"""
import datetime
import html
import json
import re
import time
import zoneinfo

from .headless import CHROMIUM
from .http import USER_AGENT
from .normalize import FetchResult, called_off, make_event, parse_time

BASE = "https://www.queenslibrary.org"
PAGE_URL = BASE + "/search/call?searchField=*&category=calendar&pageParam={n}&searchFilter=sm_pSsnVirtua:{branch}"
MAX_PAGES = 10
GOTO_ATTEMPTS = 1  # the wall resets every attempt; knocking again is just load
_RECORD = re.compile(r"arrJsonData_cal\['([^']+)'\]\s*=\s*'(.*?)';", re.S)
_ET = zoneinfo.ZoneInfo("America/New_York")
_REJECTED = re.compile(r"Request Rejected|The requested URL was rejected", re.I)
BLOCKED = ("queenslibrary.org's bot wall refuses our User-Agent (connection reset or "
           "'Request Rejected'); QPL offers no feed, and we don't disguise the bot")


def blocked_reason(pages_html, records):
    """Why a fetch that produced no records is a failure, not an empty calendar
    (pure; unit-testable). A real branch calendar always has records: an empty
    parse means we were served the WAF's rejection page or the markup changed."""
    if records:
        return None
    if any(_REJECTED.search(h) for h in pages_html):
        return BLOCKED
    return "no arrJsonData_cal records on the page (blocked or markup changed)"


def _goto(page, url):
    """Navigate, retrying a connection reset. The F5 wall resets the SECOND
    navigation of a session for some branches (Broadway's pageParam=1 failed
    every refresh from 2026-10-22 while a fresh browser loaded it fine); the
    same request a few seconds later goes through."""
    for attempt in range(GOTO_ATTEMPTS):
        try:
            return page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:  # playwright Error; only resets are retried
            if "ERR_CONNECTION_RESET" not in str(e) or attempt == GOTO_ATTEMPTS - 1:
                if "ERR_CONNECTION_RESET" in str(e):
                    raise RuntimeError(BLOCKED) from e
                raise
            time.sleep(3 * (attempt + 1))


def _pages(branch):
    """Yield the HTML of each result page for one branch, stopping at the first
    page that adds no new record ids."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, chromium_sandbox=True,
                                    args=["--disable-gpu", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(user_agent=USER_AGENT)
            seen = set()
            for n in range(MAX_PAGES):
                _goto(page, PAGE_URL.format(n=n, branch=branch))
                h = page.content()
                yield_first = n == 0
                ids = {i for i, _ in _RECORD.findall(h)}
                if not ids - seen:
                    if yield_first:  # let fetch() see a rejection page
                        yield h
                    break
                seen |= ids
                yield h
        finally:
            browser.close()


def parse_records(pages_html):
    """{jobID: record dict} from rendered result pages (pure; unit-testable)."""
    out = {}
    for h in pages_html:
        for job, raw in _RECORD.findall(h):
            if job in out:
                continue
            try:
                out[job] = json.loads(html.unescape(raw.replace("\\'", "'")))
            except ValueError:
                continue
    return out


def events_from_records(source, records):
    exclude = [t.lower() for t in (source["fetch"].get("exclude_titles") or ())]
    events, skipped = [], 0
    for rec in records.values():
        fmt = (rec.get("delivery_format") or "").lower()
        title = (rec.get("title") or "").lower()
        if (rec.get("staff_only") or "virtual" in fmt or "online" in fmt
                or called_off(rec.get("title")) or any(t in title for t in exclude)):
            skipped += 1
            continue
        url = BASE + rec["callUrl"] if rec.get("callUrl") else None
        for ts, label in (rec.get("all_times") or {}).items():
            try:
                start = datetime.datetime.fromtimestamp(int(ts), _ET)
            except (ValueError, OverflowError, OSError):
                continue
            end = None
            if " - " in (label or ""):
                end = parse_time(label.rsplit(" - ", 1)[1].strip())
            ev = make_event(source, title=rec.get("title") or "", date_=start.date(),
                            time=start.strftime("%H:%M"), end=end, url=url,
                            source_url=url, confidence="high")
            if ev:
                events.append(ev)
    return events, skipped


def fetch(source, http):
    branch = str(source["fetch"]["branch"])
    pages = list(_pages(branch))
    records = parse_records(pages)
    reason = blocked_reason(pages, records)
    if reason:
        return FetchResult(error=reason)
    events, skipped = events_from_records(source, records)
    note = f"skipped {skipped} virtual/staff-only/excluded program(s)" if skipped else None
    if not events:
        return FetchResult(note=f"no in-person programs on the branch calendar "
                                f"({len(records)} records)")
    soonest = min(events, key=lambda e: (e["date"], e["time"] or ""))
    last_activity = {"date": soonest["date"], "summary": "Next: " + soonest["title"][:120],
                     "where": "queenslibrary.org", "source_url": soonest["url"],
                     "confidence": "high"}
    return FetchResult(events=events, last_activity=last_activity, note=note)
