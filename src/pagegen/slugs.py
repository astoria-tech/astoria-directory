"""URL slugs for generated pages. Pure functions, no I/O."""
import re
import unicodedata

_NONWORD = re.compile(r"[^a-z0-9]+")


def slugify(text, maxlen=60):
    """'Old News: LIVE!' -> 'old-news-live'. Accents are folded to ASCII and
    anything else (emoji, CJK) is dropped, so a slug is always URL-safe. Long
    values truncate on a hyphen boundary to stay readable."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = _NONWORD.sub("-", s).strip("-")
    if len(s) > maxlen:
        s = s[:maxlen].rsplit("-", 1)[0].strip("-") or s[:maxlen].strip("-")
    return s


def venue_slug(community):
    """Venue path segment; falls back so an unslugifiable name still has a page."""
    return slugify(community, maxlen=48) or "venue"


def event_slug(ev):
    """'<date>-<venue>-<title>'. The leading date makes recurrences unique AND
    lets expiry decide a page is past from its path alone, with no index file."""
    date = ev.get("date") or "undated"
    return f"{date}-{venue_slug(ev.get('community'))}-{slugify(ev.get('title')) or 'event'}"
