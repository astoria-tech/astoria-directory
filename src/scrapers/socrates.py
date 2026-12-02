"""Socrates Sculpture Park fetcher. Their WordPress `programevent` list is
JS-rendered and exposes no feed, so we render the /programs/all/ page and read the
`.block-upcoming-events` cards: each is an `<a href="/event/…">` wrapping an `<h3>`
title and a `<p class="uppercase">` date line ("September 12, 2026 | 3pm – 12am").
We take the start time from that line when it's a real time; when it's the site's
"12am" all-day placeholder we fall back to the event's detail page, which carries a
schedule line (e.g. "Every Sunday … | 10 – 11 am") parsed via `parse_schedule`.
(Layout redesigned 2026-08: the old `div.card` / `.spacing-afterdate` / `a.title`
markup is gone.)"""
import re

from bs4 import BeautifulSoup

from .normalize import FetchResult, called_off, make_event, parse_date, parse_schedule

_HAS_MERIDIEM = re.compile(r"(am|pm)", re.I)
_DATEISH = re.compile(r"\b(Every|Mon|Tue|Wed|Thu|Fri|Sat|Sun|Jan|Feb|Mar|Apr|May|"
                      r"Jun|Jul|Aug|Sep|Oct|Nov|Dec)", re.I)
# Socrates publishes some programs in BOTH English and Spanish as separate cards
# (e.g. MexFest's "…Presents…" vs "…presenta…" pages), which land as cross-language
# duplicates our dedupe can't safely collapse. With `english_only`, drop the Spanish
# card. Signal: a Spanish accented char (á é í ó ú ñ / ¿¡) or an unambiguous Spanish
# marker word — Socrates' English titles carry neither. (An English title with an
# accent, e.g. "Café", would need one of the marker words too, so it stays.)
_ES_ACCENT = re.compile(r"[áéíóúñ¡¿]", re.I)
_ES_MARKER = re.compile(r"\b(presenta|para|con|del|los|las|una|círculo|cuerpo|"
                        r"historias|energético|afectivo|cognitivo)\b", re.I)


def _looks_spanish(title):
    """True if a Socrates card title is the Spanish half of a bilingual pair."""
    return bool(_ES_ACCENT.search(title) or _ES_MARKER.search(title))


def _detail_time(http, url):
    """Fetch an event's detail page and pull the start time from its schedule
    line inside `section.wyg`. Returns 'HH:MM' or None. Never raises — a missing
    time just leaves the event time-less rather than failing the whole source."""
    try:
        soup = BeautifulSoup(http.get_text(url), "lxml")
    except Exception:  # noqa: BLE001 — one bad detail page shouldn't sink the run
        return None
    section = soup.select_one("section.wyg")
    if not section:
        return None
    for el in section.find_all(["span", "p"]):
        text = el.get_text(" ", strip=True)
        if len(text) < 140 and _HAS_MERIDIEM.search(text) and _DATEISH.search(text):
            time = parse_schedule(text)["time"]
            if time:
                return time
    return None


def _list_time(raw):
    """Pull a start time from the card's date line ("… | 3pm – 12am"). Socrates
    uses a bare "12am" as an all-day placeholder, so a 00:00 result is discarded
    (the caller then falls back to the detail page)."""
    if "|" not in raw:
        return None
    time = parse_schedule(raw.split("|", 1)[1])["time"]
    return None if time in (None, "00:00") else time


def fetch(source, http):
    from .headless import render_html
    html = render_html(source["fetch"]["url"])
    soup = BeautifulSoup(html, "lxml")

    english_only = source["fetch"].get("english_only")
    seen, events = set(), []
    cards = soup.select('.block-upcoming-events a[href*="/event/"]')
    for card in cards:
        title_el = card.select_one("h3")
        date_el = card.select_one("p.uppercase") or card.select_one("p")
        if not date_el or not title_el:
            continue
        title = " ".join(title_el.get_text(" ", strip=True).split())
        if (english_only and _looks_spanish(title)) or called_off(title):
            continue
        raw = date_el.get_text(" ", strip=True)
        date = parse_date(raw.split("|")[0])
        href = (card.get("href") or "").split("?")[0]
        key = (date, title.lower())
        if not date or not title or key in seen:
            continue
        seen.add(key)
        ev = make_event(source, title=title, date_=date,
                        time=_list_time(raw) or (_detail_time(http, href) if href else None),
                        url=href or source.get("url"),
                        location="Socrates Sculpture Park, 32-01 Vernon Blvd",
                        source_url=href or source["fetch"]["url"],
                        confidence="high")
        if ev:
            events.append(ev)

    if not events:
        return FetchResult(note=f"rendered but no dated cards parsed "
                           f"({len(cards)} event links in .block-upcoming-events)")
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming programs",
        "where": "socratessculpturepark.org",
        "source_url": source["fetch"]["url"],
        "confidence": "high",
    })
