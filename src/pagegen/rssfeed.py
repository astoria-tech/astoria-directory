"""Build an RSS 2.0 feed of upcoming Astoria events from the published events list.
Dependency-light (stdlib only). Each dated event becomes an <item>; recurring rules
(no concrete date) are omitted. Companion to icsfeed.py (the .ics subscribe feed)."""
from datetime import datetime
from email.utils import format_datetime, formatdate
from xml.sax.saxutils import escape

from scrapers.util import EASTERN, strip_xml_invalid

SITE_URL = "https://calendar.astoria.app"
FEED_PATH = "/data/calendar.rss"


def _local_datetime(date_str, time_str):
    d = datetime.strptime(date_str, "%Y-%m-%d")
    if time_str:
        h, m = map(int, time_str.split(":"))
        d = d.replace(hour=h, minute=m)
    return d.replace(tzinfo=EASTERN)


def _human_when(date_str, time_str):
    try:
        d = _local_datetime(date_str, time_str)
        s = d.strftime("%A, %B %-d")
        if time_str:
            s += ", " + d.strftime("%-I:%M %p")
        return s
    except (ValueError, TypeError):
        return date_str or ""


def _rfc822_date(date_str, time_str):
    try:
        return format_datetime(_local_datetime(date_str, time_str))
    except (ValueError, TypeError):
        return formatdate()


def escape_xml(s):
    """XML-escape text, first dropping the control characters XML 1.0 forbids (a
    single stray \\x0b in a scraped title would make the whole feed unparseable)."""
    return escape(strip_xml_invalid(s))


def _slug(s):
    return "".join(c if c.isalnum() else "-" for c in (s or "").lower()).strip("-")[:48]


def build_rss(events, today, site_url=SITE_URL):
    dated = sorted((e for e in events if e.get("date")),
                   key=lambda e: (e["date"], e.get("time") or "99:99"))
    items = []
    for e in dated:
        title = e.get("title") or "Event"
        venue = e.get("location") or e.get("community") or ""
        cat = (e.get("category") or "").capitalize()
        desc = " · ".join(x for x in (_human_when(e["date"], e.get("time")), venue, cat) if x)
        link = e.get("url") or site_url
        guid = f"{link}|{e['date']}|{_slug(title)}"
        items.append(
            "    <item>\n"
            f"      <title>{escape_xml(title)}</title>\n"
            f"      <link>{escape_xml(link)}</link>\n"
            f'      <guid isPermaLink="false">{escape_xml(guid)}</guid>\n'
            f"      <pubDate>{_rfc822_date(e['date'], e.get('time'))}</pubDate>\n"
            f"      <description>{escape_xml(desc)}</description>\n"
            "    </item>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>Astoria Events</title>\n"
        f"    <link>{escape_xml(site_url)}</link>\n"
        f'    <atom:link href="{escape_xml(site_url + FEED_PATH)}" rel="self" type="application/rss+xml"/>\n'
        "    <description>Upcoming community events in Astoria, Queens — auto-collected "
        "from local venues, groups, parks, and Instagram.</description>\n"
        "    <language>en-us</language>\n"
        f"    <lastBuildDate>{formatdate()}</lastBuildDate>\n"
        + "\n".join(items) + "\n"
        "  </channel>\n"
        "</rss>\n")
    return xml.encode("utf-8")
