#!/usr/bin/env python3
"""Tiny dependency-free static server for the Astoria Community Calendar.

Runs *inside* a built `dist/<env>/`: serves that dist's `web/` at `/` and its
`data/` at `/data/`. Self-contained — resolves both relative to this file's own
location, so the same code serves dev or prod depending on which dist it's in.
Binds loopback by default; a reverse proxy terminates TLS and
exposes it publicly (dev: calendar.ubbe.nyc, prod: calendar.astoria.app).

    python3 serve.py            # 127.0.0.1:8780  (PORT overridable)
"""
from __future__ import annotations

import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

# Resolve web/ + data/ relative to this file (NOT via scrapers.paths) so serve.py
# stays dependency-free — it runs on the system python3, while importing the
# scrapers package would pull in requests/bs4/feedparser.
ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")
DATA = os.path.join(ROOT, "data")
PAGES = os.path.join(ROOT, "pages")

# Generated landing pages (see pagegen/). Prefixes match a whole path segment;
# the exact set avoids "/browse" also catching something like "/browsers".
_PAGE_PREFIXES = ("/e/", "/venue/")
_PAGE_EXACT = ("/browse", "/browse/", "/this-weekend", "/this-weekend/",
               "/today", "/today/", "/sitemap.xml", "/robots.txt")

# Static assets that are safe to cache forever *when* requested with a version
# query (?v=…). index.html references style.css/app.js with a ?v= cache-buster,
# so a deploy bumps the version and fetches fresh — the old URL can be immutable.
_VERSIONED_EXTS = (".css", ".js", ".woff2", ".woff", ".png", ".svg", ".ico", ".webp", ".jpg")

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8780"))


# The only generated files the site ever fetches from /data/ (app.js loads
# communities.json; index.html links the two feeds). Everything else that lands in
# data/ — reports, caches, logs, .bak copies — is internal and must 404.
_PUBLIC_DATA = frozenset({"communities.json", "calendar.ics", "calendar.rss"})

# Security headers on every response. The CSP is Report-Only so a missed origin
# can never break the live site; the allowed origins are the ones the frontend
# actually uses (Google Fonts, the Esri basemap tiles, the Google Form feedback
# POST) plus Cloudflare Web Analytics, which the edge injects into the page.
_CSP = "; ".join((
    "default-src 'self'",
    "script-src 'self' https://static.cloudflareinsights.com",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src https://fonts.gstatic.com",
    "img-src 'self' data: https://services.arcgisonline.com",
    "connect-src 'self' https://docs.google.com https://cloudflareinsights.com",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "object-src 'none'",
))

# C0 controls, DEL and C1 controls -> \xNN, so a crafted request line can't push
# terminal escapes into journald (the stdlib handler does the same in its own
# log_message, which ours replaces).
_CONTROL_CHARS = {c: f"\\x{c:02x}" for c in (*range(0x20), *range(0x7f, 0xa0))}


class Handler(SimpleHTTPRequestHandler):
    """Route /data/* to the data dir; everything else to web/."""

    def translate_path(self, path: str) -> str:
        """Map a URL path to a file, or "" when it must 404 (traversal out of the
        base, a non-public /data/ file). Directories map to their index.html."""
        # Strip query/fragment and normalize.
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean.startswith("/data/"):
            rel = clean[len("/data/"):]
            return os.path.join(DATA, rel) if rel in _PUBLIC_DATA else ""
        if clean.startswith(_PAGE_PREFIXES) or clean in _PAGE_EXACT:
            base, rel = PAGES, clean.lstrip("/")
        else:
            base, rel = WEB, clean.lstrip("/")
        rel = os.path.normpath(rel)
        # Block traversal out of the chosen base. Compare against base + a
        # trailing separator (not a bare startswith(base)) so a future sibling
        # dir sharing `base` as a string prefix — e.g. "pages-old/" next to
        # "pages/" — can't slip past the check; still allow the exact-match
        # case (full resolves to base itself, e.g. "/").
        full = os.path.join(base, rel)
        full_abs = os.path.abspath(full)
        if full_abs != base and not full_abs.startswith(base + os.sep):
            return ""
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        return full

    def send_head(self):
        if not self.translate_path(self.path):
            self.send_error(404, "File not found")
            return None
        return super().send_head()

    def list_directory(self, path):
        # Never list a directory; translate_path already maps dirs to index.html,
        # so this only guards against a future path slipping through.
        self.send_error(404, "File not found")
        return None

    def guess_type(self, path: str) -> str:
        # mimetypes has no mapping for .rss → serve it as a real feed type so
        # browsers/readers treat it as RSS rather than downloading it.
        if path.endswith(".rss"):
            return "application/rss+xml; charset=utf-8"
        return super().guess_type(path)

    def end_headers(self) -> None:
        # Three-tier cache so Cloudflare's edge offloads the heavy assets without
        # ever serving stale content on a normal day (a blanket 1h cache used to
        # make data fixes + frontend deploys take up to an hour to appear — the
        # recurring "still seeing the old thing" bug). The SHORT fresh TTLs are the
        # everyday freshness guarantee; `stale-if-error` (+ `stale-while-revalidate`)
        # is layered on top so the edge keeps serving the last-good copy for ~1h
        # ONLY when the origin errors (Pi/internet down) — never during normal
        # operation:
        #   versioned asset (?v=…)  -> immutable  (a deploy bumps ?v=, cache forever;
        #                                          already survives an outage as-is)
        #   /data/* (json/ics/rss)  -> 5 min fresh, then serve-stale on error up to
        #   + generated landing        1h. Refreshed every 6h AND on manual fixes;
        #     pages (pages/)          the 5-min fresh TTL keeps it near-fresh while
        #                             absorbing bursts. The landing pages regenerate
        #                             on the same 6h cadence, so same tier.
        #   HTML shell              -> 60s fresh, then serve-stale on error up to 1h.
        #                             Moved off `no-cache`: a positive max-age is what
        #                             GUARANTEES Cloudflare stores a fresh entry it can
        #                             serve stale during an outage (`no-cache` may leave
        #                             nothing storable). 60s ≈ instant propagation — a
        #                             new ?v= still appears within a minute.
        # Serving a STALE shell is safe here because the shell references its CSS/JS by
        # `?v=<token>` on STABLE filenames (style.css?v=…, app.js?v=…), so the referenced
        # immutable asset always exists — UNLIKE content-hashed-filename sites where a
        # stale shell can point at a purged bundle.
        parts = urlsplit(self.path)
        if "v=" in parts.query and parts.path.endswith(_VERSIONED_EXTS):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        elif (parts.path.startswith("/data/")
              or parts.path.startswith(_PAGE_PREFIXES)
              or parts.path in _PAGE_EXACT):
            self.send_header("Cache-Control", "public, max-age=300, stale-while-revalidate=60, stale-if-error=3600")
        else:
            self.send_header("Cache-Control", "public, max-age=60, stale-if-error=3600")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy-Report-Only", _CSP)
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:
        # Quieter logs for journald, with control characters escaped.
        message = (fmt % args).translate(_CONTROL_CHARS)
        print("%s - %s" % (self.address_string(), message))


def main() -> None:
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Astoria Community Calendar serving {ROOT} on http://{HOST}:{PORT}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
