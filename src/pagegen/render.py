"""HTML templates for the generated landing pages. Pure string building — the
caller does all I/O.

Every page is plain semantic HTML reusing the app's stylesheet. Deliberately no
app.js and no Leaflet: these are text-and-links pages for people arriving from a
search result or a pasted link, and loading a map library for decoration would
be the wrong trade. Location renders as an address plus an external maps link.
"""
import html
import json
import re
from datetime import datetime, timedelta
from urllib.parse import quote

from scrapers.util import EASTERN, safe_href

from .slugs import event_slug, venue_slug

# A machine-readable breadcrumb in each event page so expiry can rewrite the page
# later using only the file itself — no side index to keep in sync.
META_PREFIX = "<!--astoria-meta "
PASSED_MARKER = "<!--astoria-passed-->"
_META_RE = re.compile(re.escape(META_PREFIX) + r"(\{.*?\})-->", re.S)

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
           "Saturday", "Sunday"]
_BYDAY = {"Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday",
          "Thu": "Thursday", "Fri": "Friday", "Sat": "Saturday",
          "Sun": "Sunday"}
_ORDINAL_WORDS = {1: "first", 2: "second", 3: "third", 4: "fourth", -1: "last"}

SITE_NAME = "Astoria Community Calendar"
# The one link-preview image every page shares (src/web/og.png, cut by
# src/scripts/build_og.py). Its size is fixed, so the tags can state it.
OG_IMAGE_ALT = ("Astoria Community Calendar: the Hell Gate Bridge over the "
                "East River at sunrise")


def escape_html(s):
    return html.escape(str(s or ""), quote=True)


def _ext_link(url, text, cls=""):
    """Anchor for a scheme-checked, externally-sourced URL. Third-party links
    carry rel=nofollow/ugc/noopener + target=_blank; internal links (/e/,
    /venue/, /browse, /) never go through this helper. Returns "" when the
    url is unsafe/missing so the caller can fall back to plain text."""
    href = safe_href(url)
    if not href:
        return ""
    cls_attr = f' class="{escape_html(cls)}"' if cls else ""
    return (f'<a{cls_attr} href="{escape_html(href)}" rel="nofollow ugc noopener" '
            f'target="_blank">{text}</a>')


def iso_start(ev):
    """schema.org startDate: '2026-07-24T19:30:00-04:00', or a bare date when the
    event has no clock time (schema.org permits date-only). Uses America/New_York
    so DST is handled — a July event is -04:00, a January one -05:00."""
    d = ev.get("date")
    if not d:
        return None
    t = ev.get("time")
    if not t:
        return d
    try:
        return datetime.strptime(f"{d} {t}", "%Y-%m-%d %H:%M").replace(
            tzinfo=EASTERN).isoformat()
    except ValueError:
        return d


def iso_end(ev):
    """schema.org endDate from the optional `end` ("HH:MM"), same day as the
    start — or the NEXT day when the end clock is at/behind the start (a 10 PM
    show ending 1 AM), the same cross-midnight rule app.js applies. None when
    there is no timed start or no end to pair it with."""
    d, t, e = ev.get("date"), ev.get("time"), ev.get("end")
    if not (d and t and e):
        return None
    try:
        start = datetime.strptime(f"{d} {t}", "%Y-%m-%d %H:%M")
        end = datetime.strptime(f"{d} {e}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    if end <= start:
        end += timedelta(days=1)
    return end.replace(tzinfo=EASTERN).isoformat()


def fmt_short_date(d):
    """'Sep 24' — disambiguates the <title>s of a series' dated occurrences."""
    try:
        dt = datetime.strptime(d, "%Y-%m-%d")
    except (ValueError, TypeError):
        return ""
    return f"{dt.strftime('%b')} {dt.day}"


def fmt_date(d):
    try:
        dt = datetime.strptime(d, "%Y-%m-%d")
    except (ValueError, TypeError):
        return d or ""
    return f"{WEEKDAY_NAMES[dt.weekday()]}, {dt.strftime('%B')} {dt.day}, {dt.year}"


def fmt_time(t):
    try:
        h, m = (int(x) for x in t.split(":"))
    except (ValueError, AttributeError):
        return ""
    ap = "PM" if h >= 12 else "AM"
    h12 = ((h + 11) % 12) + 1
    return f"{h12}:{m:02d} {ap}"


def describe_rule(ev):
    """'Trivia Night — every Tuesday, 8:00 PM' from a recurring rule. Rules are
    described, never expanded: app.js owns expansion and duplicating it here
    would be a second implementation free to drift."""
    r = ev.get("recurring") or {}
    day = _BYDAY.get(r.get("byday"), "")
    if r.get("freq") == "weekly":
        when = f"every {day}".strip() if day else "regularly"
    else:
        nth = _ORDINAL_WORDS.get(r.get("nth"))
        if day and nth:
            when = f"the {nth} {day}"
        elif day:
            when = f"monthly on the {day}"
        else:
            when = "regularly"
    t = fmt_time(ev.get("time"))
    return f"{when}, {t}" if t else when


def maps_link(ev):
    if isinstance(ev.get("lat"), (int, float)) and isinstance(ev.get("lng"), (int, float)):
        return f"https://www.openstreetmap.org/?mlat={ev['lat']}&mlon={ev['lng']}#map=18/{ev['lat']}/{ev['lng']}"
    loc = ev.get("location")
    return f"https://www.openstreetmap.org/search?query={quote(loc)}" if loc else ""


def read_meta(page_html):
    """Parse the astoria-meta breadcrumb back out of a rendered page."""
    m = _META_RE.search(page_html or "")
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except ValueError:
        return {}


def _shell(*, title, description, path, body, site, asset_v, jsonld=None,
           noindex=False, meta=None):
    base = (site.get("base_url") or "").rstrip("/")
    canonical = f"{base}{path}"
    robots = ('\n  <meta name="robots" content="noindex">'
              if noindex or not site.get("indexable") else "")
    # Escape "<" in embedded JSON so a title containing markup (e.g.
    # "<script>...") can never be read as a tag by the HTML parser — needed
    # for both the ld+json <script> block and the meta HTML comment.
    ld_json = json.dumps(jsonld).replace("<", "\\u003c") if jsonld else ""
    ld = (f'\n  <script type="application/ld+json">{ld_json}</script>'
          if jsonld else "")
    # The meta block additionally lives inside an HTML comment, which ends at
    # "-->" rather than at "<" — so a title containing "-->" would otherwise
    # terminate the comment early and spill raw JSON into the page body.
    # "-" is JSON's escape for "-", so json.loads still round-trips the
    # original string; only the comment-bound copy needs this.
    meta_json = (json.dumps(meta).replace("<", "\\u003c").replace("--", "-\\u002d")
                 if meta else "")
    crumb = (f"{META_PREFIX}{meta_json}-->" if meta else "")
    v = f"?v={escape_html(asset_v)}" if asset_v else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape_html(title)}</title>
  <meta name="description" content="{escape_html(description)}">
  <link rel="canonical" href="{escape_html(canonical)}">{robots}
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{SITE_NAME}">
  <meta property="og:title" content="{escape_html(title)}">
  <meta property="og:description" content="{escape_html(description)}">
  <meta property="og:url" content="{escape_html(canonical)}">
  <meta property="og:image" content="{escape_html(base)}/og.png">
  <meta property="og:image:width" content="1200">
  <meta property="og:image:height" content="630">
  <meta property="og:image:alt" content="{escape_html(OG_IMAGE_ALT)}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{escape_html(title)}">
  <meta name="twitter:description" content="{escape_html(description)}">
  <meta name="twitter:image" content="{escape_html(base)}/og.png">
  <meta name="twitter:image:alt" content="{escape_html(OG_IMAGE_ALT)}">
  <link rel="stylesheet" href="/style.css{v}">{ld}
</head>
<body class="page">{crumb}
  <header class="page-head">
    <p class="page-home"><a href="/">Astoria Community Calendar</a></p>
  </header>
  <main class="wrap page-main">
{body}
  </main>
  <footer class="footer">
    <div class="wrap">
      <p><a href="/">See everything on in Astoria →</a></p>
    </div>
  </footer>
</body>
</html>
"""


def _event_li(ev):
    """Each row's primary link stays on-site (`/e/<slug>`) so venue pages,
    /today, /this-weekend and the "Also at <venue>" section all cross-link to
    our own event pages — otherwise those 200+ pages are orphans, reachable
    only via sitemap.xml. The authoritative external link (when the scraped
    url has a safe scheme) rides along as a secondary "details" link."""
    when = fmt_date(ev.get("date"))
    t = fmt_time(ev.get("time"))
    ext = _ext_link(ev.get("url") or ev.get("source_url") or "",
                    "details ↗", cls="ext-link")
    extra = f" {ext}" if ext else ""
    return (f'      <li><a href="/e/{escape_html(event_slug(ev))}">{escape_html(ev.get("title"))}</a>'
            f'{extra}'
            f' <span class="when">{escape_html(when)}{(" · " + t) if t else ""}</span>'
            f' <span class="where">{escape_html(ev.get("community"))}</span></li>')


def event_page(ev, site, venue_events, asset_v):
    title = ev.get("title") or "Event"
    venue = ev.get("community") or ""
    when = fmt_date(ev.get("date"))
    t = fmt_time(ev.get("time"))
    desc = f"{title} — {when}{(' at ' + t) if t else ''} at {venue} in Astoria, Queens."
    href = safe_href(ev.get("url") or ev.get("source_url") or "")
    cta = _ext_link(href, "Details &amp; tickets →", cls="cta-btn") if href else ""
    vslug = venue_slug(venue)
    ml = maps_link(ev)
    others = [e for e in (venue_events or [])
              if e.get("date") and event_slug(e) != event_slug(ev)][:8]
    body = f"""    <article class="page-event">
      <h1>{escape_html(title)}</h1>
      <p class="page-when">{escape_html(when)}{(" · " + t) if t else ""}</p>
      <p class="page-where">{escape_html(venue)}{(" · " + escape_html(ev.get("location"))) if ev.get("location") else ""}</p>
      {f'<p>{cta}</p>' if cta else ""}
      {f'<p><a href="{escape_html(ml)}">Open in maps</a></p>' if ml else ""}
      <p><a href="/venue/{escape_html(vslug)}">More at {escape_html(venue)} →</a></p>
    </article>"""
    if others:
        body += ('\n    <section class="page-more">\n      <h2>Also at '
                 + escape_html(venue) + "</h2>\n      <ul>\n"
                 + "\n".join(_event_li(e) for e in others) + "\n      </ul>\n    </section>")
    base = (site.get("base_url") or "").rstrip("/")
    # Google's event rich result REQUIRES name, startDate and location with an
    # address; description, endDate, image, eventStatus and
    # eventAttendanceMode are the recommended fields it warns about. The
    # address is the scraped location string when there is one (schema.org
    # allows Text); without one, the venue NAME is not an address Google can
    # parse, so fall back to the locality this calendar covers.
    place = {"@type": "Place", "name": venue,
             "address": ev.get("location") or {
                 "@type": "PostalAddress", "addressLocality": "Astoria",
                 "addressRegion": "NY", "addressCountry": "US"}}
    if isinstance(ev.get("lat"), (int, float)) and isinstance(ev.get("lng"), (int, float)):
        place["geo"] = {"@type": "GeoCoordinates",
                        "latitude": ev["lat"], "longitude": ev["lng"]}
    ld = {
        "@context": "https://schema.org", "@type": "Event", "name": title,
        "description": desc,
        "startDate": iso_start(ev),
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "url": f"{base}/e/{event_slug(ev)}",
        "image": [f"{base}/og.png"],
        "location": place,
    }
    end = iso_end(ev)
    if end:
        ld["endDate"] = end
    if href:
        ld["offers"] = {"@type": "Offer", "url": href}
    # The date is in the <title> because a weekly series publishes one page
    # per occurrence, and without it a third of the event pages shared a
    # title with a sibling — which reads to a search engine as duplicates.
    short = fmt_short_date(ev.get("date"))
    return _shell(title=f"{title} — {short + ' at ' if short else ''}{venue}, Astoria",
                  description=desc,
                  path=f"/e/{event_slug(ev)}", body=body, site=site,
                  asset_v=asset_v, jsonld=ld,
                  meta={"date": ev.get("date"), "community": venue, "title": title})


def venue_page(name, community, events, rules, site, asset_v):
    community = community or {}
    slug = venue_slug(name)
    blurb = community.get("description") or f"Upcoming events at {name} in Astoria, Queens."
    body = [f'    <article class="page-venue">\n      <h1>{escape_html(name)}</h1>',
            f'      <p>{escape_html(blurb)}</p>']
    own_link = _ext_link(community.get("url"), f"{escape_html(name)}'s own site →")
    if own_link:
        body.append(f'      <p>{own_link}</p>')
    if events:
        body.append('    </article>\n    <section class="page-more">\n      <h2>Upcoming</h2>\n      <ul>')
        body.extend(_event_li(e) for e in events)
        body.append("      </ul>\n    </section>")
    else:
        body.append("    </article>")
    if rules:
        body.append('    <section class="page-more">\n      <h2>Regular events</h2>\n      <ul>')
        body.extend(f'      <li>{escape_html(r.get("title"))} — {escape_html(describe_rule(r))}</li>'
                    for r in rules)
        body.append("      </ul>\n    </section>")
    base = (site.get("base_url") or "").rstrip("/")
    ld = {
        "@context": "https://schema.org", "@type": "Place", "name": name,
        "url": f"{base}/venue/{slug}",
        "address": {"@type": "PostalAddress", "addressLocality": "Astoria",
                    "addressRegion": "NY"},
    }
    return _shell(title=f"{name} — upcoming events in Astoria",
                  description=blurb, path=f"/venue/{slug}",
                  body="\n".join(body), site=site, asset_v=asset_v, jsonld=ld,
                  meta={"name": name, "slug": slug})


def list_page(slug, heading, intro, events, site, asset_v):
    body = [f'    <article class="page-list">\n      <h1>{escape_html(heading)}</h1>',
            f'      <p>{escape_html(intro)}</p>\n    </article>']
    if events:
        body.append('    <section class="page-more">\n      <ul>')
        body.extend(_event_li(e) for e in events)
        body.append("      </ul>\n    </section>")
    else:
        body.append('    <p class="empty">Nothing listed right now — '
                    '<a href="/">see the full calendar</a>.</p>')
    return _shell(title=f"{heading} — Astoria community calendar",
                  description=intro, path=f"/{slug}", body="\n".join(body),
                  site=site, asset_v=asset_v)


def browse_page(venues, site, asset_v):
    rows = "\n".join(
        f'      <li><a href="/venue/{escape_html(s)}">{escape_html(n)}</a> '
        f'<span class="when">{c} upcoming</span></li>'
        for n, s, c in venues)
    body = (f'    <article class="page-list">\n      <h1>Venues in Astoria</h1>\n'
            f'      <p>Every place with something coming up.</p>\n    </article>\n'
            f'    <section class="page-more">\n      <ul>\n{rows}\n      </ul>\n'
            f'    </section>')
    return _shell(title="Astoria venues — community calendar",
                  description="Browse Astoria venues and their upcoming events.",
                  path="/browse", body=body, site=site, asset_v=asset_v)


def withdrawn_stub(meta, site, asset_v):
    """Replaces the page of a FUTURE event that is no longer on the calendar —
    merged into a duplicate by the dedupe passes, renamed at its source, or
    cancelled. passed_stub would say "this event has passed", which is untrue
    here. Same contract otherwise: the link keeps working, the page is noindex,
    and it points at the venue. If the event comes back, the next generate()
    simply overwrites this with the live page."""
    title = meta.get("title") or "This event"
    venue = meta.get("community") or ""
    slug = meta.get("slug") or event_slug(meta)
    body = (f'    {PASSED_MARKER}\n    <article class="page-event">\n'
            f'      <h1>{escape_html(title)}</h1>\n'
            f'      <p>This listing is no longer on the calendar.</p>\n')
    if venue:
        body += (f'      <p><a href="/venue/{escape_html(venue_slug(venue))}">See what\'s coming up at '
                 f'{escape_html(venue)} →</a></p>\n')
    body += '    </article>'
    return _shell(title=f"{title} — no longer listed",
                  description="This listing is no longer on the calendar.",
                  path=f"/e/{slug}", body=body, site=site,
                  asset_v=asset_v, noindex=True, meta=meta)


def passed_stub(meta, site, asset_v):
    """Replaces an event page once its date is behind us: the shared link keeps
    working, but the page is noindex and points at what's next instead.

    `meta` normally round-trips off the page's own astoria-meta breadcrumb
    (read_meta), in which case event_slug(meta) faithfully reproduces the
    on-disk slug. But when a page predates that breadcrumb (or it's otherwise
    unreadable), the caller falls back to a synthetic meta built from the
    directory name — re-slugifying that name as a *title* would mangle it, so
    the caller passes the real slug through as meta["slug"] and we prefer it."""
    title = meta.get("title") or "This event"
    venue = meta.get("community") or ""
    slug = meta.get("slug") or event_slug(meta)
    vslug = venue_slug(venue)
    body = (f'    {PASSED_MARKER}\n    <article class="page-event">\n'
            f'      <h1>{escape_html(title)}</h1>\n'
            f'      <p>This event has passed.</p>\n')
    if venue:
        body += (f'      <p><a href="/venue/{escape_html(vslug)}">See what\'s coming up at '
                  f'{escape_html(venue)} →</a></p>\n')
    body += '    </article>'
    return _shell(title=f"{title} — past event", description="This event has passed.",
                  path=f"/e/{slug}", body=body, site=site,
                  asset_v=asset_v, noindex=True)


def venue_passed_stub(meta, site, asset_v):
    """Replaces a venue page once it no longer has any current events or
    recurring rules (mirrors passed_stub for events): the shared /venue/<slug>
    link keeps working, but the page is noindex and sends visitors to the live
    directory instead of a listing that's gone stale. Idempotent via the same
    PASSED_MARKER convention expire_venues checks before rewriting."""
    name = meta.get("name") or "This venue"
    slug = meta.get("slug") or venue_slug(name)
    body = (f'    {PASSED_MARKER}\n    <article class="page-venue">\n'
            f'      <h1>{escape_html(name)}</h1>\n'
            f'      <p>Nothing currently listed here.</p>\n'
            f'      <p><a href="/browse">Browse Astoria venues →</a> · '
            f'<a href="/">See everything on in Astoria →</a></p>\n    </article>')
    return _shell(title=f"{name} — Astoria community calendar",
                  description="Nothing currently listed here.",
                  path=f"/venue/{slug}", body=body, site=site,
                  asset_v=asset_v, noindex=True)
