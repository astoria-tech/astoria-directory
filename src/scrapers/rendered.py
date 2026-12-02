"""Generic configurable render-and-parse fetcher for JS event lists.

Renders the page headlessly, selects repeating event items by CSS, and pulls a
title / date / time / link from each via configured selectors. One code path
covers many plugins (Modern Events Calendar, Squarespace summary blocks, EventON,
…) — add a new site by writing selectors in its `fetch` block, not new code:

  "fetch": {
    "type": "rendered",
    "url":   "https://…/events/",
    "item":  ".mec-event-article",        # repeating event container (required)
    "title": "h3.mec-event-title",        # title text (required)
    "date":  ".mec-start-date-label",     # element whose text holds the date (required)
    "time":  ".mec-start-time",           # optional element whose text holds the time
    "link":  ".mec-color-hover",          # optional <a>; else the item's first href
    "exclude_titles": ["Zoom"]            # optional case-insensitive title substrings to drop
    "title_fixed": "General meeting"     # optional: publish this title instead of the
                                          # scraped one (still required to find the item);
                                          # for sites whose "title" is a speaker line
  }

`exclude_titles` mirrors the meetup fetcher's: for a venue whose calendar mixes in a
program we don't list, e.g. Noguchi's Zoom-only drawing class. The dropped count
goes in the note.
"""
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from .normalize import FetchResult, make_event, parse_date, parse_time, parse_time_range

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
# a scheme-less BARE HOST like "www.3amtarot.com" or "foo.org/bar" — as opposed to a
# real relative path ("products/x", "2026/07/ev") or a bare file ("flyer.pdf"). The
# first path segment must look like a hostname with a real TLD; urljoin would
# otherwise glue it onto the base path and 404 (e.g. astoriabookshop.com/www.3amtarot.com).
_BARE_HOST = re.compile(r"^(?:www\.[^/\s]+|[a-z0-9-]+(?:\.[a-z0-9-]+)+)(?:[/?#]|$)", re.I)
_FILE_EXT = re.compile(r"^[^/\s]+\.(?:pdf|html?|jpe?g|png|gif|php|aspx?|docx?)(?:[/?#]|$)", re.I)


def absolutize_url(base, href):
    """Resolve an event href against the page URL. Handles the case urljoin gets
    wrong: a scheme-less external link ('www.x.com') that must become 'https://www.x.com'
    rather than a relative path off the base."""
    href = (href or "").strip()
    if not href:
        return base
    if _SCHEME.match(href):          # already absolute (http:, https:, mailto:, …)
        return href
    if href.startswith("//"):        # protocol-relative
        return "https:" + href
    if href.startswith("/"):         # site-relative
        return urljoin(base, href)
    first = href.split("/", 1)[0]    # scheme-less, no leading slash
    if "." in first and not _FILE_EXT.match(href) and _BARE_HOST.match(href):
        return "https://" + href     # a bare external host, not a relative path
    return urljoin(base, href)


# Query parameters that only track a click. Everything else in a query can name the
# page itself — betterastoria.com's events listing exists only as `/?page_id=23` —
# so the whole query must not be dropped (it used to be, sending those links to the
# bare home page).
_TRACKING = re.compile(r"^(?:utm_\w+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|_ga|_gl|igshid|ref|ref_src)$", re.I)


def clean_url(url):
    """Drop tracking parameters from `url`, keeping any query that addresses the page."""
    parts = urlparse(url or "")
    if not parts.query:
        return url
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not _TRACKING.match(k)]
    return urlunparse(parts._replace(query=urlencode(kept)))


def _text(el, sel):
    node = el.select_one(sel) if sel else None
    return " ".join(node.get_text(" ", strip=True).split()) if node else None


def _date_raw(item, cfg):
    """The raw value behind `date_attr`, read off the item itself or — with
    `date_attr_sel` — off a descendant carrying it. Semantic markup like
    `<local-time datetime="2026-09-26T20:30:00Z">` usually sits on a CHILD of the
    row, and that attribute is far safer than the rendered text beside it: the
    text often reads "8:30 PM UTC", which would publish a time four hours wrong."""
    src = item
    if cfg.get("date_attr_sel"):
        src = item.select_one(cfg["date_attr_sel"]) or item
    return src.get(cfg["date_attr"], "")


def _date(item, cfg):
    """Date from an attribute (`date_attr`, optionally epoch seconds) or the text
    of the `date` selector."""
    if cfg.get("date_attr"):
        raw = _date_raw(item, cfg)
        if cfg.get("date_epoch"):
            m = re.match(r"\s*(\d{9,})", raw)   # leading unix timestamp
            return parse_date(int(m.group(1))) if m else None
        return parse_date(raw)
    return parse_date(_text(item, cfg.get("date")))


def fetch(source, http):
    from .headless import render_html
    cfg = source["fetch"]
    html = render_html(cfg["url"], wait_for=cfg.get("wait_for"),
                       min_count=cfg.get("min_count", 1))
    soup = BeautifulSoup(html, "lxml")
    items = soup.select(cfg["item"])

    # optional location/keyword filter for multi-location calendars (e.g. keep
    # only the Astoria/Queens events from a region-wide feed)
    filt = cfg.get("filter")  # {"sel": ".evo_location_name", "contains": "Queens"}

    exclude = [t.lower() for t in (cfg.get("exclude_titles") or ())]
    seen, events, skipped, excluded = set(), [], 0, 0
    for it in items:
        if filt:
            hay = (_text(it, filt.get("sel")) if filt.get("sel") else
                   " ".join(it.get_text(" ", strip=True).split())) or ""
            if filt["contains"].lower() not in hay.lower():
                skipped += 1
                continue
        title = _text(it, cfg.get("title"))
        date = _date(it, cfg)
        if not title or not date:
            continue
        if any(t in title.lower() for t in exclude):
            excluded += 1
            continue
        if cfg.get("title_fixed"):
            title = cfg["title_fixed"]
        if cfg.get("time"):
            # A range cell ("6:30 PM - 7:30 PM", Mindbody's widget) makes dateutil
            # give up; fall back to the range parser's start time.
            time_txt = _text(it, cfg["time"])
            time = parse_time(time_txt) or parse_time_range(time_txt)
        elif cfg.get("date_attr") and not cfg.get("date_epoch"):
            # An ISO datetime carries both halves; reuse it so a tz-aware stamp is
            # Eastern-converted once rather than re-parsed from display text.
            time = parse_time(_date_raw(it, cfg))
        else:
            time = None
        if cfg.get("link"):
            link_el = it.select_one(cfg["link"])
            href = absolutize_url(cfg["url"], (link_el.get("href") if link_el else "")
                               or source.get("url"))
        else:
            # No configured selector: prefer the item's first SAME-SITE anchor (the
            # event's own detail link), not a stray external reference inside the
            # listing (a vendor site / a national campaign page — e.g. the Astoria
            # Bookshop's Tarot Tuesday links out to 3amtarot.com). Fall back to the
            # listing page we scraped, which does render the event.
            base = urlparse(cfg["url"]).netloc
            href = cfg["url"]
            for a in it.select("a[href]"):
                cand = absolutize_url(cfg["url"], a.get("href"))
                if urlparse(cand).netloc == base:
                    href = cand
                    break
        key = (date, title.lower())
        if key in seen:
            continue
        seen.add(key)
        # A roving series (a screening club that moves between bars) states its
        # venue per card; capture it when a `location` selector is configured so
        # those events can pin to the right place. Without one we keep the old
        # behavior — the source's own name, which a single-venue source wants.
        location = (_text(it, cfg["location"]) if cfg.get("location") else None) \
            or source.get("name")
        href = clean_url(href)
        ev = make_event(source, title=title, date_=date, time=time,
                        url=href, location=location,
                        source_url=href, confidence="high")
        if ev:
            events.append(ev)

    note = f"exclude_titles dropped {excluded} listing(s)" if excluded else None
    if not events:
        return FetchResult(note=note or f"rendered but no events parsed "
                           f"({len(items)} '{cfg['item']}' items; check selectors)")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, note=note, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming events",
        "where": cfg["url"].split("/")[2],
        "source_url": cfg["url"],
        "confidence": "high",
    })
