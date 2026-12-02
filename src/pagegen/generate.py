"""Write the landing pages into dist/<env>/pages/.

Additive by design: the directory is NEVER wiped, so a link someone pasted last
week keeps working. Each run (re)writes pages for current events, then rewrites
any page whose date has passed into a noindex 'this event has passed' stub.
"""
import datetime
import json
import os
import re

from scrapers.util import EASTERN

from .render import (
    PASSED_MARKER,
    browse_page,
    event_page,
    list_page,
    passed_stub,
    read_meta,
    venue_page,
    venue_passed_stub,
    withdrawn_stub,
)
from .slugs import event_slug, venue_slug

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ASSET_VERSION_RE = re.compile(r"(?:style\.css|app\.js)\?v=([A-Za-z0-9._-]+)")


def load_site(base_dir):
    """Per-env {base_url, indexable}. Deliberately NOT in sources.json, which
    `make promote-sources` copies dev->prod wholesale. Any problem reading it
    defaults to not-indexable: the safe direction is not publishing."""
    try:
        with open(os.path.join(base_dir, "site.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        return {"base_url": str(cfg.get("base_url") or ""),
                "indexable": bool(cfg.get("indexable"))}
    except (OSError, ValueError, AttributeError, TypeError):
        return {"base_url": "", "indexable": False}


def asset_version(web_dir):
    """The ?v= cache-buster from index.html, so pages reference the same
    immutable stylesheet URL as the app and there's one place to bump."""
    try:
        with open(os.path.join(web_dir, "index.html"), encoding="utf-8") as fh:
            m = _ASSET_VERSION_RE.search(fh.read())
        return m.group(1) if m else ""
    except OSError:
        return ""


def weekend_range(today):
    """Fri-Sun. Mon-Thu look ahead to the coming weekend; Fri/Sat/Sun start today
    so the page never advertises days already gone."""
    wd = today.weekday()
    start = today + datetime.timedelta(days=4 - wd) if wd <= 3 else today
    return start, start + datetime.timedelta(days=6 - start.weekday())


def _write(path, text):
    """Write only when the bytes differ, so a page's mtime is the last time
    its content actually changed — that mtime is the sitemap's <lastmod>.
    Rewriting every page every 6h made every lastmod "today", which tells a
    crawler nothing and teaches Google to ignore the field."""
    try:
        with open(path, encoding="utf-8") as fh:
            if fh.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return True


def _lastmod(pages_dir, rel, fallback):
    """The Eastern date a page last changed (see _write)."""
    try:
        mtime = os.path.getmtime(os.path.join(pages_dir, rel, "index.html"))
    except OSError:
        return fallback
    return datetime.datetime.fromtimestamp(mtime, EASTERN).date().isoformat()


def _write_page(pages_dir, rel, text):
    _write(os.path.join(pages_dir, rel, "index.html"), text)


def expire_past(pages_dir, today, site, asset_v):
    """Rewrite event pages whose date has passed into noindex stubs. The date is
    the leading part of the slug, so deciding needs no index file; the page's own
    astoria-meta breadcrumb supplies the title/venue for the stub."""
    edir = os.path.join(pages_dir, "e")
    if not os.path.isdir(edir):
        return 0
    stamp, n = today.isoformat(), 0
    for slug in os.listdir(edir):
        d = slug[:10]
        if not _DATE_RE.match(d) or d >= stamp:
            continue
        path = os.path.join(edir, slug, "index.html")
        try:
            with open(path, encoding="utf-8") as fh:
                existing = fh.read()
        except OSError:
            continue
        if PASSED_MARKER in existing:      # already a stub — idempotent
            continue
        # A page written before the astoria-meta breadcrumb existed (or one
        # that's otherwise unreadable) has no meta to recover — fall back to
        # a synthetic one, but carry the real on-disk slug through explicitly
        # so passed_stub's canonical/og:url point at the page's actual URL
        # rather than a re-slugified (and 404ing) guess. See passed_stub.
        meta = read_meta(existing) or {"date": d, "community": "", "title": slug,
                                       "slug": slug}
        _write(path, passed_stub(meta, site, asset_v))
        n += 1
    return n


def expire_withdrawn(pages_dir, current_slugs, today, site, asset_v):
    """Stub the pages of events that are still in the FUTURE but no longer on
    the calendar. expire_past only ever reaches an event once its date passes,
    so until then a page whose event was merged away by dedupe (MoMI's "Spin
    Series" beside the surviving "Summer Spin Series"), renamed, or cancelled
    stayed live, indexable and self-canonical — out of the sitemap and linked
    from nowhere, a near-duplicate of a real page. 146 of them on 2026-09-24.
    Same idempotency and never-delete rules as expire_past; a page whose event
    returns is overwritten with the live page on the next run."""
    edir = os.path.join(pages_dir, "e")
    if not os.path.isdir(edir):
        return 0
    stamp, n = today.isoformat(), 0
    for slug in os.listdir(edir):
        d = slug[:10]
        if not _DATE_RE.match(d) or d < stamp or slug in current_slugs:
            continue
        path = os.path.join(edir, slug, "index.html")
        try:
            with open(path, encoding="utf-8") as fh:
                existing = fh.read()
        except OSError:
            continue
        if PASSED_MARKER in existing:
            continue
        meta = read_meta(existing) or {"date": d, "community": "", "title": slug}
        _write(path, withdrawn_stub({**meta, "slug": slug}, site, asset_v))
        n += 1
    return n


def expire_venues(pages_dir, current_slugs, site, asset_v):
    """Rewrite venue pages that are no longer in the current venue set into
    noindex 'nothing currently listed' stubs — mirrors expire_past for event
    pages. A venue can lose its page's currency when its events and recurring
    rules all disappear (closed, source dropped, etc.); without this the page
    lingers on disk forever, indexable, listing long-past events. Idempotent
    via PASSED_MARKER, and — like everything in pagegen — never deletes."""
    vdir = os.path.join(pages_dir, "venue")
    if not os.path.isdir(vdir):
        return 0
    n = 0
    for slug in os.listdir(vdir):
        if slug in current_slugs:
            continue
        path = os.path.join(vdir, slug, "index.html")
        try:
            with open(path, encoding="utf-8") as fh:
                existing = fh.read()
        except OSError:
            continue
        if PASSED_MARKER in existing:      # already a stub — idempotent
            continue
        meta = read_meta(existing) or {"name": slug, "slug": slug}
        _write(path, venue_passed_stub(meta, site, asset_v))
        n += 1
    return n


def generate(artifact, today, pages_dir, web_dir):
    """Write every page for `today`, then expire anything now in the past.
    Communities come from the artifact itself, so no registry argument is needed."""
    site = load_site(os.path.dirname(pages_dir))
    asset_v = asset_version(web_dir)
    stamp = today.isoformat()
    events = artifact.get("events") or []
    dated = sorted((e for e in events if e.get("date") and e["date"] >= stamp),
                   key=lambda e: (e["date"], e.get("time") or "99:99"))
    rules = [e for e in events if not e.get("date") and e.get("recurring")]

    by_venue, rules_by_venue = {}, {}
    for e in dated:
        by_venue.setdefault(e.get("community") or "", []).append(e)
    for r in rules:
        rules_by_venue.setdefault(r.get("community") or "", []).append(r)

    for e in dated:
        _write_page(pages_dir, os.path.join("e", event_slug(e)),
                    event_page(e, site, by_venue.get(e.get("community") or "", []),
                               asset_v))

    communities = {c.get("name"): c for cat in (artifact.get("categories") or [])
                   for c in (cat.get("communities") or [])}
    venue_rows = []
    for name in sorted(set(by_venue) | set(rules_by_venue)):
        if not name:
            continue
        evs, rls = by_venue.get(name, []), rules_by_venue.get(name, [])
        _write_page(pages_dir, os.path.join("venue", venue_slug(name)),
                    venue_page(name, communities.get(name), evs, rls, site, asset_v))
        venue_rows.append((name, venue_slug(name), len(evs)))

    ws, we = weekend_range(today)
    _write_page(pages_dir, "today", list_page(
        "today", "Astoria today", "Everything happening in Astoria today.",
        [e for e in dated if e["date"] == stamp], site, asset_v))
    _write_page(pages_dir, "this-weekend", list_page(
        "this-weekend", "This weekend in Astoria",
        "Friday through Sunday around the neighborhood.",
        [e for e in dated if ws.isoformat() <= e["date"] <= we.isoformat()],
        site, asset_v))
    _write_page(pages_dir, "browse", browse_page(venue_rows, site, asset_v))

    base = (site.get("base_url") or "").rstrip("/")
    # (url, lastmod). The app's own page ("/") is rebuilt from fresh data on
    # every refresh, so today is honest for it; every generated page carries
    # the date its content last changed.
    rels = (["today", "this-weekend", "browse"]
            + [f"venue/{s}" for _, s, _ in venue_rows]
            + [f"e/{event_slug(e)}" for e in dated])
    entries = ([(f"{base}/", stamp)]
               + [(f"{base}/{r}", _lastmod(pages_dir, r, stamp)) for r in rels])
    _write(os.path.join(pages_dir, "sitemap.xml"),
           '<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "".join(f"  <url><loc>{u}</loc><lastmod>{m}</lastmod></url>\n"
                     for u, m in entries)
           + "</urlset>\n")

    _write(os.path.join(pages_dir, "robots.txt"),
           f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n"
           if site.get("indexable") else "User-agent: *\nDisallow: /\n")

    current_venue_slugs = {s for _, s, _ in venue_rows}
    current_event_slugs = {event_slug(e) for e in dated}
    return {"events": len(dated), "venues": len(venue_rows),
            "expired": expire_past(pages_dir, today, site, asset_v),
            "withdrawn": expire_withdrawn(pages_dir, current_event_slugs, today,
                                          site, asset_v),
            "expired_venues": expire_venues(pages_dir, current_venue_slugs,
                                            site, asset_v)}
