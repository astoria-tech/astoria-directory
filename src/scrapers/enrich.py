"""Recover a start time from an event's own linked page.

Fetchers sometimes land a dated event with no time because the list/feed they
scraped doesn't carry one — but the event's detail page usually does. This runs
as a post-scrape enrichment (refresh.py) over events that have a date but no time:
fetch the linked page (cached HTTP, no render) and look for a start time, first in
structured schema.org `Event.startDate`, then in a short schedule-ish text node.

Conservative on purpose — a wrong time is worse than none: JSON-LD is trusted;
the text fallback only accepts short leaf nodes that look like a schedule line and
skips venue-hours boilerplate ("open every day 9am–sunset").
"""
import json
import re

from bs4 import BeautifulSoup

from .normalize import parse_schedule, parse_time

_LDJSON = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.S | re.I)
_HAS_TIME = re.compile(r"\d\s*[ap]\.?\s?m", re.I)
_SKIP = re.compile(r"open every day|gallery hours|park hours|hours:|sunset|dawn|dusk|daily", re.I)
# A listing/calendar page (many events) — a stray time on it isn't tied to *our*
# event, so we only trust structured JSON-LD there, never the loose text scan.
_LIST_URL = re.compile(r"/(events|events-directory|calendar|calendar\.page|"
                       r"whats-on|programs|schedule|all)/?$", re.I)


def _iter_ld_objects(block):
    try:
        data = json.loads(block)
    except (ValueError, TypeError):
        return
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            yield node
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def _jsonld_time(html):
    for block in _LDJSON.findall(html):
        for obj in _iter_ld_objects(block):
            if isinstance(obj, dict) and "Event" in str(obj.get("@type", "")) and obj.get("startDate"):
                t = parse_time(obj["startDate"])
                if t:
                    return t
    return None


def _text_time(html):
    soup = BeautifulSoup(html, "lxml")
    for el in soup.find_all(["time", "span", "p", "li"]):
        if el.find(True):                       # leaf-ish nodes only
            continue
        text = " ".join(el.get_text(" ", strip=True).split())
        if 0 < len(text) < 120 and _HAS_TIME.search(text) and not _SKIP.search(text):
            t = parse_schedule(text)["time"] or parse_time(text)
            if t:
                return t
    return None


def find_time_on_page(http, url):
    """Return 'HH:MM' from the event's page, or None. Never raises."""
    if not url or not url.startswith("http"):
        return None
    try:
        html = http.get_text(url)
    except Exception:  # noqa: BLE001 — dead link / timeout → no time
        return None
    t = _jsonld_time(html)                       # structured, event-specific — trust it
    if t or _LIST_URL.search(url):               # on a listing page, JSON-LD only
        return t
    return _text_time(html)                       # a detail page — scan its schedule line
