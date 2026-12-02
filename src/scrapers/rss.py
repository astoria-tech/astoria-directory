"""RSS/Atom fetcher: for blogs and news sites (WordPress /feed/, etc.). These are
articles, not calendar events, so this yields a last_activity freshness signal
from the newest entry rather than events."""
import feedparser

from .normalize import FetchResult, parse_date


def fetch(source, http):
    url = source["fetch"]["url"]
    text = http.get_text(url, accept="application/rss+xml, application/atom+xml, */*")
    feed = feedparser.parse(text)
    if not feed.entries:
        return FetchResult(error="no feed entries")

    entry = feed.entries[0]
    when = entry.get("published") or entry.get("updated")
    last_activity = {
        "date": parse_date(when),
        "summary": "Latest post: " + (entry.get("title") or "").strip()[:120],
        "where": url.split("/")[2],
        "source_url": entry.get("link") or url,
        "confidence": "high",
    }
    return FetchResult(last_activity=last_activity)
