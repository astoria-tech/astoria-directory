"""Shared data shapes + normalization helpers for the scrapers.

Keeps the served event schema in one place: events are
{date, time, title, community, category, url, location, source_url, confidence}.
"""
import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from dateutil import parser as dateparser

from .util import EASTERN, safe_href


# Feeds vary: WordPress iCal carries TZID=America/New_York, but Luma (and other
# API feeds) emit UTC (`...Z`). Convert any tz-AWARE datetime to Eastern wall-clock
# so the stored date + time read as they do locally; naive datetimes (already
# local/floating) pass through untouched.
def _eastern(dt):
    return dt.astimezone(EASTERN) if dt.tzinfo is not None else dt


@dataclass
class FetchResult:
    """What every fetcher returns. `events` are normalized + dated; `last_activity`
    is the freshness signal for the community card; `error` records an isolated
    failure without aborting the run; `note` is a diagnostic explaining an empty
    result (e.g. "0 VEVENTs", "no Event JSON-LD") so parser rot is visible."""
    events: list = field(default_factory=list)
    last_activity: dict | None = None
    error: str | None = None
    note: str | None = None


# Map a free-text event category (iCal CATEGORIES, NYC Parks event_categories,
# etc.) to one of our category ids. First substring hit wins.
CATEGORY_KEYWORDS = [
    ("comedy", "arts"), ("music", "arts"), ("piano", "arts"), ("concert", "arts"),
    ("art", "arts"),
    ("theat", "arts"), ("film", "arts"), ("movie", "arts"), ("dance", "arts"),
    ("exhibit", "arts"), ("galler", "arts"), ("craft", "arts"), ("class", "arts"),
    ("workshop", "arts"), ("perform", "arts"), ("cultur", "arts"),
    ("book", "meetups"), ("author", "meetups"), ("read", "meetups"),
    ("sport", "sports"), ("fitness", "sports"), ("run", "sports"),
    ("yoga", "sports"), ("walk", "sports"), ("bike", "sports"),
    ("park", "parks"), ("garden", "parks"), ("outdoor", "parks"),
    ("nature", "parks"), ("clean", "parks"), ("greenmarket", "parks"),
    ("volunteer", "mutualaid"), ("mutual", "mutualaid"), ("donat", "mutualaid"),
    ("food", "mutualaid"), ("pantry", "mutualaid"),
    ("civic", "neighborhood"), ("communit", "neighborhood"),
    ("government", "neighborhood"), ("family", "neighborhood"),
    ("kid", "neighborhood"), ("children", "neighborhood"), ("market", "neighborhood"),
]


def map_category(text, default):
    t = (text or "").lower()
    for needle, cid in CATEGORY_KEYWORDS:
        if needle in t:
            return cid
    return default


def parse_date(value):
    """Parse anything date-ish -> 'YYYY-MM-DD', or None. Accepts datetime/date,
    epoch seconds, and ISO/loose strings."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return _eastern(value).date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return datetime.utcfromtimestamp(value).date().isoformat()
    try:
        # _eastern matters for tz-aware strings too: a UTC "…Z" startDate (Webflow,
        # Luma) for a 9 PM ET show parses to 01:00 NEXT-day UTC — without the
        # conversion the event lands on the wrong date. Naive strings pass through.
        return _eastern(dateparser.parse(str(value), fuzzy=True)).date().isoformat()
    except (ValueError, OverflowError, TypeError):
        return None


def parse_time(value):
    """Parse a start time -> 'HH:MM' (24h), or None when there's no clock time."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = _eastern(value)
    else:
        try:
            dt = _eastern(dateparser.parse(str(value), fuzzy=True))
        except (ValueError, OverflowError, TypeError):
            return None
    # an all-day / date-only value parses to midnight — treat as "no time"
    if dt.hour == 0 and dt.minute == 0:
        return None
    return dt.strftime("%H:%M")


# --- deterministic schedule-string parsing (no LLM) --------------------------
# Turns a free-text schedule line — e.g. "Every Sunday starting June 7 | 10–11 am"
# or "Trivia Tuesdays at 8pm" — into a start time, a recurrence rule, and/or a
# one-off date. Lets fetchers recover the time AND re-derive recurring rules that
# would otherwise need a human/LLM pass.
WEEKDAYS = {
    "monday": "Mon", "tuesday": "Tue", "wednesday": "Wed", "thursday": "Thu",
    "friday": "Fri", "saturday": "Sat", "sunday": "Sun",
}
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
            "fourth": 4, "4th": 4, "last": -1}
_TIME_TOKEN = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", re.I)


def _to_24h(hour, meridiem):
    hour %= 12
    return hour + 12 if meridiem.lower().startswith("p") else hour


def parse_time_range(seg):
    """Start time from a range like '10 – 11 am' / '5 – 7:00pm' / '8pm' -> 'HH:MM'.
    A bare start inherits the range's am/pm; it flips to am if applying the end's
    meridiem would put start after end (so '11 – 1pm' -> 11:00, not 23:00).
    Returns None when there's no am/pm to disambiguate."""
    toks = [(int(h), int(mm or 0), (mer or "").lower().replace(".", ""))
            for h, mm, mer in _TIME_TOKEN.findall(seg or "") if 1 <= int(h) <= 12]
    if not toks:
        return None
    end_idx = next((i for i, t in enumerate(toks) if t[2]), None)
    if end_idx is None:       # no am/pm anywhere → too ambiguous
        return None
    start_h, start_m, start_mer = toks[0]
    end_h, _, end_mer = toks[end_idx]
    sh = _to_24h(start_h, start_mer or end_mer)
    if end_idx > 0 and sh > _to_24h(end_h, end_mer):
        sh = _to_24h(start_h, "am")
    return f"{sh:02d}:{start_m:02d}"


# A clock time or range embedded in a longer date line: "Thu, Dec 10, 2026,
# 6:30–8pm", "January 11, 2027 at 7:00 p.m.", "Feb 18, 7–11 p.m.". The lookbehind
# stops the day-of-month or year ("10," / "2026 6:30") being read as an hour; a
# meridiem is required on the (last) clock so a bare "10" is never a time.
_MER = r"(a\.?\s?m\.?|p\.?\s?m\.?)"
_CLOCK_RANGE = re.compile(
    rf"(?<![\d:])(\d{{1,2}})(?::(\d{{2}}))?\s*{_MER}?\s*(?:–|—|-|to)\s*"
    rf"(\d{{1,2}})(?::(\d{{2}}))?\s*{_MER}(?![a-z])", re.I)
_CLOCK_ONE = re.compile(rf"(?<![\d:])(\d{{1,2}})(?::(\d{{2}}))?\s*{_MER}(?![a-z])", re.I)


def clock_range(text):
    """(start 'HH:MM' | None, end 'HH:MM' | None, text with the clock removed)
    from a date line that may carry a time. The earliest clock in the text wins
    (a list of session times reads as its first). A start without its own am/pm
    inherits the end's, flipping to am when that would put it after the end
    ('11–1 p.m.' -> 11:00). Midnight is returned as-is; callers that use 12:00
    a.m. as a "no time" marker drop it themselves."""
    text = text or ""
    cands = [m for m in (_CLOCK_RANGE.search(text), _CLOCK_ONE.search(text)) if m]
    cands = [m for m in cands if 1 <= int(m.group(1)) <= 12]
    if not cands:
        return None, None, text
    m = min(cands, key=lambda c: (c.start(), -len(c.group(0))))
    rest = (text[:m.start()] + " " + text[m.end():]).strip(" ,")
    if m.re is _CLOCK_ONE:
        h, mm, mer = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        return f"{_to_24h(h, mer):02d}:{mm:02d}", None, rest
    sh, sm, smer = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    eh, em, emer = int(m.group(4)), int(m.group(5) or 0), m.group(6)
    if not 1 <= eh <= 12:
        return None, None, text
    end24 = _to_24h(eh, emer)
    start24 = _to_24h(sh, smer or emer)
    if not smer and start24 > end24:
        start24 = _to_24h(sh, "am")
    return f"{start24:02d}:{sm:02d}", f"{end24:02d}:{em:02d}", rest


def parse_recurrence(text):
    """Recurrence rule from text -> {'freq','byday'[,'nth']} or None.
    'first/last <weekday>' → monthly; 'every <weekday>' or plural '<weekday>s' → weekly."""
    tl = " ".join((text or "").lower().split())
    for name, abbr in WEEKDAYS.items():
        m = re.search(rf"\b(first|second|third|fourth|last|1st|2nd|3rd|4th)\s+{name}\b", tl)
        if m:
            return {"freq": "monthly", "byday": abbr, "nth": ORDINALS[m.group(1)]}
    for name, abbr in WEEKDAYS.items():
        if re.search(rf"\bevery\s+{name}\b", tl) or re.search(rf"\b{name}s\b", tl):
            return {"freq": "weekly", "byday": abbr}
    return None


def parse_schedule(text):
    """Parse a schedule line into {time, recurring, date}. The part after a '|'
    (if any) is treated as the time; the part before as the date/recurrence."""
    text = " ".join((text or "").split())
    left, right = (text.split("|", 1) if "|" in text else (text, text))
    recurring = parse_recurrence(left)
    return {
        "time": parse_time_range(right),
        "recurring": recurring,
        "date": None if recurring else parse_date(left),
    }


# A venue that calls a listing off often keeps it up with the title prefixed
# ("CANCELLED: Outdoor Movie: ..." on Hunters Point Parks, "POSTPONED TILL FURTHER
# NOTICE Climate Week ..." on Socrates). Fetchers that see such titles skip them
# rather than publish a night that isn't happening.
_CALLED_OFF = re.compile(r"^\W*(cancell?ed|postponed)\b", re.IGNORECASE)


def called_off(title):
    """True if a listing's title leads with CANCELLED/CANCELED/POSTPONED."""
    return bool(_CALLED_OFF.match(title or ""))


def make_event(source, *, title, date_, time=None, end=None, url=None, location=None,
               source_url=None, confidence="medium"):
    """Build a normalized event row, inheriting community + category from the
    source. Returns None if there's no title or no resolvable date.

    `end` is an optional 'HH:MM' end time — only a few structured sources
    (iCal DTEND, JSON-LD endDate) publish one, so the key is omitted entirely
    when unknown rather than shipping a null on every event."""
    # Decode HTML entities once, centrally: feeds vary in whether they emit
    # "Dungeons &amp; Dragons" (Squarespace/FullCalendar JSON) or a literal "&",
    # and an undecoded entity ships as a visible glitch in the title/venue.
    title = html.unescape((title or "").strip())
    location = html.unescape(location) if location else location
    # Links are scraped, so untrusted: an unsafe scheme (javascript:, data:, ...)
    # is treated exactly like a missing url, here, once, before anything renders.
    url = safe_href(url) or None
    source_url = safe_href(source_url) or None
    fallback_url = safe_href(source.get("url")) or None
    d = parse_date(date_)
    if not title or not d:
        return None
    ev = {
        "date": d,
        "time": time,
        "title": title,
        "community": source.get("_community") or source.get("name"),
        "category": source.get("_category"),
        "url": url or fallback_url,
        "location": location,
        "source_url": source_url or url or fallback_url,
        "confidence": confidence,
    }
    # Only carry an end time when it's a real clock time distinct from the start;
    # a source that stamps DTEND == DTSTART (or a date-only end) tells us nothing.
    if end and end != time:
        ev["end"] = end
    return ev


def within_window(event, today, weeks=10):
    """True if a dated event is from `today` through ~`weeks` out."""
    d = event.get("date")
    if not d:
        return False
    try:
        ed = datetime.strptime(d, "%Y-%m-%d").date()
    except ValueError:
        return False
    return today <= ed <= today.fromordinal(today.toordinal() + weeks * 7)


# Common words that carry no venue/event identity — excluded from the token-overlap
# tests below so a shared "park"/"astoria"/"night" doesn't cause a false match.
_STOPWORDS = {"the", "at", "and", "of", "a", "an", "in", "on", "for", "to", "with",
         "astoria", "queens", "lic", "nyc", "ny", "park", "plaza", "garden",
         "gardens", "bar", "pub", "tavern", "hall", "center", "centre", "museum",
         "brewing", "brewery", "beersmiths", "cafe", "kitchen", "house", "room",
         "taproom", "tap", "studio", "space", "sculpture", "state", "co",
         "company", "night", "club", "astorias"}
# Clipped spellings folded onto the full word, for significant-token comparison only.
# A REPLACEMENT, not an addition: 'Little Egypt Fest' (31st Ave Open Street's site) and
# 'Little Egypt Festival' (its own Instagram post) must yield the SAME token set for
# dedupe_primary's equality branch; adding 'festival' beside 'fest' would leave the
# sets unequal. Display titles are untouched.
_TOKEN_SYNONYMS = {"fest": "festival"}
_AT_SUFFIX = re.compile(r"\s+(?:at|@)\s+(.+)$", re.I)
_LEADING_ARTICLE = re.compile(r"^(?:the|a|an)\s+")
# A trailing "Main Title | Subtitle" tagline (aggregators love these, e.g.
# "Friday the 13th Part II | 45th Anniversary"). Stripped for dedupe keying only.
_SUBTITLE = re.compile(r"\s*\|\s*.+$")
# Trailing borough/neighborhood qualifiers on a venue name, stripped for dedupe
# keying only (never for display) so "SingleCut Beersmiths QNS" keys the same as
# "SingleCut Beersmiths" — different sources tag the same venue slightly differently.
_GEO_QUALIFIER = re.compile(r"\s+(?:qns|queens|astoria|lic|long island city|nyc|ny)$")
# A parenthetical suffix on a venue name — an IG handle or an aside, e.g. "SingleCut
# Beersmiths (@singlecutqns)" or "The Bonnie (backyard)". Dropped BEFORE _normalize_text (which
# would otherwise leave the handle text behind), for dedupe keying only.
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)")
_WEEKDAY_ABBRS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _normalize_text(s):
    """Lowercase, drop apostrophes so a possessive folds onto its plain form
    ("Farmer's Market" == "Farmers Market"; a bare space-substitution would leave a
    stray "s" token and split the venue-scoped/title passes), strip other
    punctuation/emoji to spaces, collapse whitespace."""
    s = (s or "").lower().replace("’", "").replace("'", "")  # curly + straight
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


# Spaces adjacent to digits, joined in the EQUALITY keys (normalize_title's output and
# venue_key) so "Grove 34" == "Grove34" and "5 Year Anniversary" == "5year
# anniversary" — sources spell the same name both ways. NOT applied to significant_tokens:
# the token-overlap passes need words intact ("the 13th"/"Part II | 45th" would fuse
# into garbage tokens and break subset/fuzzy relations).
_DIGIT_SPACE = re.compile(r"\s+(?=\d)|(?<=\d)\s+")
# Ordinal suffix on a NUMBERED STREET NAME — "31st Ave" vs "31 Ave", "30th Ave" vs
# "30 Ave". Astoria is almost entirely numbered streets, so sources spelling the same
# venue both ways silently split every venue-scoped dedupe pass (this shipped a triple
# of one zine-club event). VENUE KEYS ONLY, never titles: stripping ordinals from a
# title would turn "13th"/"45th" into sub-4-char noise and drop them from significant_tokens,
# breaking the subset/fuzzy overlap the "Part II | 45th Anniversary" case relies on.
_ORDINAL = re.compile(r"\b(\d+)(?:st|nd|rd|th)\b")
# A dotted acronym — "Q.E.D." — becomes "q e d" once _normalize_text turns each period into a
# space, so a source writing it that way splits from one writing "QED". Collapse a run
# of single letters back into one token ("q e d" -> "qed"). VENUE KEYS ONLY, never
# titles (a title's stray single-letter words shouldn't fuse). Additive, like _ORDINAL.
_ACRONYM = re.compile(r"\b(?:[a-z] )+[a-z]\b")
# Generic venue-TYPE descriptors a source may append (or omit) after the venue's real
# name — "Mad Donkey Beer Bar & Grill" vs the IG's bare "Mad Donkey". Stripped as a
# trailing run for venue KEYING ONLY (never display), so the two key the same. Kept
# distinct from _STOPWORDS (which serves significant_tokens): "garden"/"hall"/"club" are identity
# words for many Astoria venues (Bohemian Hall Beer Garden, Variety Boys & Girls Club)
# and are deliberately NOT here.
# NYC DOT's program is "Open Streets"; sources name one block both ways ("31st Ave
# Open Street" vs "31st Ave Open Streets"), splitting every venue-scoped pass — this
# shipped a doubled calligraphy workshop on 2026-11-01. Fold the plural for venue
# KEYING ONLY. Narrow on purpose (the phrase, not a generic plural strip): the street
# number still keys, so 31st vs 34th Ave stay apart.
_OPEN_STREETS = re.compile(r"\bopen streets\b")
# The same block also gets spelled "31st Ave" (official site) vs "31st Avenue" (an
# ig-events extraction of the venue name), which split the venue key just like the
# Open Street(s) plural did and hid two of that day's vendor duplicates from
# dedupe_fuzzy. Fold the abbreviation for venue KEYING ONLY — a whole word, so it
# never touches an unrelated token that merely contains "ave".
_AVENUE_ABBR = re.compile(r"\bavenue\b")
_VENUE_DESC = {"beer", "bar", "grill", "grille", "restaurant", "kitchen",
               "lounge", "tavern", "pub", "cafe", "bistro", "eatery"}

# A curated alias table (normalized spelling -> canonical raw name) that venue_key
# resolves through before its usual normalization. For venue-name variants that are
# NOT safe to fold generically (a "Roman Catholic"/"Hall" strip would over-merge —
# see _VENUE_DESC's comment on identity words), but ARE known, specific, one-venue
# spelling splits: "Bohemian Hall & Beer Garden" vs "Bohemian Beer Garden", "St.
# Joseph Church" vs "St. Joseph Roman Catholic Church". Installed once per refresh
# by refresh.py from sources.json's top-level `venue_aliases`; empty by default so
# normalize.py stays pure/offline-testable without it.
_VENUE_ALIASES = {}


def set_venue_aliases(aliases):
    """Install a curated {name: canonical name} table for venue_key to resolve
    through. Call once near the start of a refresh; tests can call with {} to reset."""
    global _VENUE_ALIASES
    _VENUE_ALIASES = {_normalize_text(k): v for k, v in (aliases or {}).items()}


def _strip_venue_desc(s):
    """Drop a TRAILING run of generic venue-type descriptor words, but only while >2
    words remain — so 'mad donkey beer bar grill' -> 'mad donkey' (matching the bare
    'Mad Donkey'), while a genuine two-word name like 'Astoria Bar' / 'Astoria Kitchen'
    is left INTACT rather than folding onto a bare 'astoria' and colliding with every
    other Astoria venue."""
    words = s.split()
    while len(words) > 2 and words[-1] in _VENUE_DESC:
        words.pop()
    return " ".join(words)


def venue_key(community):
    """Normalize a community/venue for dedupe BUCKETING (keying only, never display):
    drop a parenthetical '(@handle)'/'(aside)' and a trailing borough qualifier, fold
    numbered-street ordinals, collapse dotted acronyms ('Q.E.D.' -> 'qed'), fold the
    'Avenue'/'Ave' abbreviation, and drop a trailing run of generic venue-type
    descriptors ('Mad Donkey Beer Bar & Grill' -> 'mad donkey'), so 'SingleCut
    Beersmiths (@singlecutqns)', 'SingleCut Beersmiths QNS', and 'SingleCut
    Beersmiths' — or '31 Ave Open Street' and '31st Ave Open Street', or '31st Ave
    Open Street' and '31st Avenue Open Streets', or 'Q.E.D. Astoria' and 'QED
    Astoria', or 'Mad Donkey' and 'Mad Donkey Beer Bar & Grill' — all key the same.
    A name in the curated alias table (set_venue_aliases) is resolved to its
    canonical spelling first, e.g. 'Bohemian Hall & Beer Garden' -> 'Bohemian Beer
    Garden'."""
    community = _VENUE_ALIASES.get(_normalize_text(community or ""), community)
    s = _GEO_QUALIFIER.sub("", _normalize_text(_PARENTHETICAL.sub("", community or "")))
    s = _ACRONYM.sub(lambda m: m.group(0).replace(" ", ""), s)
    s = _OPEN_STREETS.sub("open street", s)
    s = _AVENUE_ABBR.sub("ave", s)
    s = _strip_venue_desc(s)
    return _DIGIT_SPACE.sub("", _ORDINAL.sub(r"\1", s))


_ALPHA_RUN = re.compile(r"[a-z]+")


def significant_tokens(s):
    """Significant (identity-bearing) tokens: len>=4, not a stopword.

    A MIXED alphanumeric word also contributes its alphabetic run — "grove34" yields
    {grove34, grove}, "5year" yields {5year, year} — so a venue its own site writes
    "Grove34 5year Anniversary" still overlaps an aggregator's "Grove 34 5 Year
    Anniversary Show". Without this the two share only "anniversary" and ship as a
    visible duplicate.

    Strictly ADDITIVE: the original token is always kept, so relations that already
    work are unaffected ("13th" stays "13th"; its "th" run is too short to count).
    Splitting instead of augmenting would drop "13th"/"45th" below the length floor
    and break the Part II / 45th Anniversary fuzzy merge."""
    out = set()
    for t in _normalize_text(s).split():
        t = _TOKEN_SYNONYMS.get(t, t)
        if len(t) >= 4 and t not in _STOPWORDS:
            out.add(t)
        if not t.isalpha():
            for run in _ALPHA_RUN.findall(t):
                if len(run) >= 4 and run not in _STOPWORDS:
                    out.add(run)
    return out


# A geo suffix an Instagram handle appends with no space ("@RaisingAstoriaNYC",
# "@SomethingQNS") that the handle's own spaced name never carries ("Raising
# Astoria"). _fused_tokens ONLY, same spirit as _GEO_QUALIFIER (which needs a
# preceding space and so can't see a fused suffix like this).
_HANDLE_GEO_SUFFIX = re.compile(r"(?:nyc|qns)$")


def _fused_tokens(s):
    """Run-together forms of a normalized title, split by how many words each spans:
    `singles` (one long word >=8 chars — a name written run-together, 'catvideofest',
    'astoriazineclub') vs `multi` (>=2 adjacent words joined — the SPACED spelling
    'cat'+'video'+'fest' -> 'catvideofest'). This is what lets a run-together name and
    its spaced form bridge, even though significant_tokens (kept deliberately clean) shares
    nothing between them.

    Used ONLY by the tightly-guarded curator pass + the human-adjudicated dupe audit,
    NEVER the >=3 fuzzy floor — inflating shared counts there would fold two different
    simultaneous events together (the reason fusion is kept out of significant_tokens).

    ADDITIVE: a curator tagging a handle with no space also strips a trailing "nyc"/
    "qns" the spaced primary title never repeats ("@RaisingAstoriaNYC" vs "Raising
    Astoria"), so each candidate also registers its geo-suffix-stripped form alongside
    the full one (both kept; nothing is replaced)."""
    words = _normalize_text(s).split()
    singles, multi = set(), set()
    n = len(words)
    for i in range(n):
        acc = ""
        for j in range(i, n):
            acc += words[j]
            if len(acc) >= 8:
                bucket = singles if j == i else multi
                bucket.add(acc)
                stripped = _HANDLE_GEO_SUFFIX.sub("", acc)
                if len(stripped) >= 8:
                    bucket.add(stripped)
    return singles, multi


def fused_match(a, b):
    """True if titles a,b share a run-together multi-word NAME — 'CatVideoFest' vs
    'Cat Video Fest', 'astoriazineclub' vs 'Astoria Zine Club'. Requires >=1 side to be
    a genuine multi-word bridge; a bare shared long word (single==single, e.g. both
    just say 'celebration') is a coincidence, not a name match, so it does NOT count."""
    sa, ma = _fused_tokens(a)
    sb, mb = _fused_tokens(b)
    return bool((ma & mb) or (ma & sb) or (sa & mb))


def _weekday(date_str):
    try:
        return _WEEKDAY_ABBRS[datetime.strptime(date_str, "%Y-%m-%d").weekday()]
    except (ValueError, TypeError):
        return None


def _minutes_since_midnight(t):
    try:
        h, m = t.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def times_close(a, b, tol=60):
    """Times match if within `tol` minutes, or if either is missing (wildcard)."""
    am, bm = _minutes_since_midnight(a), _minutes_since_midnight(b)
    return am is None or bm is None or abs(am - bm) <= tol


def strip_venue_suffix(title, community):
    """Drop a trailing 'at/@ <venue>' from a title ONLY when the tail names the
    community (shares a significant token) — 'Outdoor Cinema at Socrates Sculpture
    Park' -> 'Outdoor Cinema' for the community 'Socrates Sculpture Park' — while a
    title where 'at X' is meaningful (or names a DIFFERENT place) is left intact.
    Keying only, never display."""
    t = title or ""
    if not community:
        return t
    m = _AT_SUFFIX.search(t)
    if m and (significant_tokens(m.group(1)) & significant_tokens(community)):
        return t[:m.start()]
    return t


def normalize_title(title, community=None, strip_subtitle=False):
    """Normalized title for dedupe. Strips a trailing 'at/@ <venue>' ONLY when the
    tail names the community (shares a significant token) — so aggregator titles like
    'Garden Party ... at Access Oasis' match the same event without that suffix, while
    a title where 'at X' is meaningful (or names a different place) is left intact.
    With `strip_subtitle`, also drops a trailing '| tagline' (used by the venue-scoped
    key so 'Foo | 45th Anniversary' folds onto 'Foo' at the same venue+date — NOT the
    cross-venue pass, where a bare 'Trivia' must stay distinct per venue)."""
    t = title or ""
    if strip_subtitle:
        t = _SUBTITLE.sub("", t)
    t = strip_venue_suffix(t, community)
    # drop a leading article so "The Jest Kidding! …" == "Jest Kidding! …";
    # join digit-adjacent spaces so "Grove 34 5 Year…" == "Grove34 5year…"
    return _DIGIT_SPACE.sub("", _LEADING_ARTICLE.sub("", _normalize_text(t)))


def event_key(event):
    """Identity for dedupe: normalized title (venue-suffix + subtitle-aware) + date +
    geo-normalized community. So a flyer's 'Friday the 13th Part II | 45th Anniversary'
    at 'SingleCut Beersmiths QNS' folds onto the venue's own 'Friday the 13th Part II'
    at 'SingleCut Beersmiths' on the same date. Venue-scoped, so it never merges across
    venues (that's dedupe_title_date's job, which keeps full titles)."""
    return (normalize_title(event.get("title"), event.get("community"), strip_subtitle=True),
            event.get("date") or event.get("recurring", {}).get("byday"),
            venue_key(event.get("community")))


def suppress_recurring_dups(dated, recurring, report=None):
    """Drop a DATED event when a RECURRING event already covers it: same community,
    the dated event's weekday == the rule's byday, times within an hour, and the
    titles share a significant token (e.g. an IG-dated 'Trivia Tuesday' @ The Bonnie
    folds into the recurring 'Trivia Night at The Bonnie' every Tue). Community-scoped,
    so trivia at a different bar is never suppressed."""
    rec_by_com = {}
    for r in recurring:
        rec_by_com.setdefault(_normalize_text(r.get("community")), []).append(r)
    out = []
    for e in dated:
        wd = _weekday(e.get("date"))
        match = next((
            r for r in rec_by_com.get(_normalize_text(e.get("community")), [])
            if r.get("recurring", {}).get("byday") == wd
            and times_close(e.get("time"), r.get("time"))
            and (significant_tokens(e.get("title")) & significant_tokens(r.get("title")))), None)
        if match is None:
            out.append(e)
        elif report is not None:
            report.append({"method": "dated event covered by recurring rule",
                           "dropped": e, "kept": match})
    return out


def dedupe(events, report=None):
    """Drop duplicate events, keeping the first (manual_events are passed first so
    curated rows win over scraped ones). If `report` is given, append a record per
    drop: {method, dropped, kept} — the audit of what matched what."""
    seen, out = {}, []
    for e in events:
        k = event_key(e)
        if k in seen:
            if report is not None:
                report.append({"method": "same title+date+venue (venue-suffix-normalized)",
                               "dropped": e, "kept": seen[k]})
            continue
        seen[k] = e
        out.append(e)
    return out


def apply_dupe_supersedes(events, supersedes, report=None):
    """Manual 'supersede with fallback' for duplicate events no safe deterministic rule
    can catch. Each rule names a `keep` selector (the authoritative listing) and a
    `defer` selector (the copy to hide): when BOTH are present in a run the deferred copy
    is dropped, but when the keeper is ABSENT (its source stopped listing the event) the
    deferred copy is RETAINED — so coverage is never lost. Selectors match on any of
    {date, source_url (substring), community (venue_key-equal, so a selector written
    against a venue's canonical spelling still matches a scrape that came back under a
    known alias — e.g. a rule's "SingleCut Beersmiths" also matches a scraped "SingleCut",
    the same venue_aliases table every other venue-scoped pass resolves through),
    title_contains (substring)}, with every provided field required; omit `date` for a standing rule
    that catches a recurring double-listing every time. A standing rule (no `date` in
    `keep`) is DATE-PAIRED — a deferred copy is dropped only when a keeper exists on the
    SAME date, so a keeper on one week can't suppress a defer copy on a week it doesn't
    cover (that once dropped a QED board-game night the group's Meetup hadn't listed yet).
    A dated `keep` already pins the date. A rule with `same_time: true` also needs a
    keeper at the SAME date and start minute (a missing time never matches), so one
    venue-wide rule can cover an aggregator that re-posts a venue's whole program under
    another name without touching anything the venue doesn't list itself (2026-12-28,
    the Queens LGBT Center on events.qns.com). The curated long-tail fallback — the
    deterministic passes handle the mechanical cases. Only actual drops are logged."""
    def _sel_match(e, sel):
        if not sel:
            return False
        if "date" in sel and e.get("date") != sel["date"]:
            return False
        if "source_url" in sel and sel["source_url"] not in (e.get("source_url") or ""):
            return False
        if "community" in sel and venue_key(sel["community"]) != venue_key(e.get("community")):
            return False
        title_contains = sel.get("title_contains")
        return not title_contains or title_contains.lower() in (e.get("title") or "").lower()

    drop = set()
    for rule in supersedes or []:
        keep_sel, defer_sel = rule.get("keep"), rule.get("defer")
        keepers = [e for e in events if _sel_match(e, keep_sel)]
        if not keepers:
            continue  # keeper absent this run -> retain the deferred copy (fallback)
        # Standing rule (no explicit keep date): a defer copy is only superseded by a
        # keeper sharing its date. A dated keep is already pinned to one date.
        date_paired = not (keep_sel or {}).get("date")
        keeper_dates = {e.get("date") for e in keepers}
        same_time = bool(rule.get("same_time"))
        for e in events:
            if id(e) in drop or _sel_match(e, keep_sel):
                continue  # never drop a keeper itself
            if not _sel_match(e, defer_sel):
                continue
            if date_paired and e.get("date") not in keeper_dates:
                continue  # no keeper on this defer's date -> keep it (coverage)
            keeper = next((k for k in keepers if k.get("date") == e.get("date")), keepers[0])
            if same_time:
                keeper = next((k for k in keepers if e.get("time") and k.get("time") == e["time"]
                               and k.get("date") == e.get("date")), None)
                if keeper is None:
                    continue  # nothing of the keeper's at that minute -> keep it (coverage)
            drop.add(id(e))
            if report is not None:
                report.append({"method": f"dupe_supersede: {rule.get('reason', '')}",
                               "dropped": e, "kept": keeper})
    return [e for e in events if id(e) not in drop]


def cap_series(events, max_per=8):
    """Flood guard: cap how many instances of one repeating series (same
    community + title) survive, keeping the soonest. Stops a single source (e.g. a
    daily NYC Parks class) from ballooning the dataset. Returns (kept, trimmed).

    The cap counts DATES, not rows (2026-11-28): every showing on a kept date stays.
    Counting rows let QED's 6pm + 9:15pm open mic spend two slots per night, so the
    late show was trimmed from the very first night it ran twice."""
    dates, kept, trimmed = {}, [], 0
    for e in sorted(events, key=lambda e: (e.get("date") or "", e.get("time") or "")):
        k = (" ".join((e.get("community") or "").lower().split()),
             " ".join((e.get("title") or "").lower().split()))
        seen = dates.setdefault(k, set())
        if e.get("date") not in seen and len(seen) >= max_per:
            trimmed += 1
            continue
        seen.add(e.get("date"))
        kept.append(e)
    return kept, trimmed


def dedupe_title_date(events, report=None):
    """Second-pass dedupe across sources by (normalized title, date), keeping the
    first — so an aggregator's copy of an event we already have from a primary or
    curated source doesn't show up twice. Pass curated/primary events first."""
    seen, out = {}, []
    for e in events:
        k = (normalize_title(e.get("title")), e.get("date"))
        if k in seen:
            if report is not None:
                report.append({"method": "same title+date, any venue (aggregator copy)",
                               "dropped": e, "kept": seen[k]})
            continue
        seen[k] = e
        out.append(e)
    return out


def is_second_showing(a, b):
    """True when two rows are separate showings of one event off ONE source page:
    same venue, title, date and page (source_url minus query), different known
    start times. The test `split_second_showings` applies; check_dupes uses it so
    the audit doesn't flag (and the dupe job doesn't re-merge) a matinee + evening."""
    pa = (a.get("source_url") or "").split("?")[0]
    return (bool(pa) and pa == (b.get("source_url") or "").split("?")[0]
            and bool(a.get("time")) and bool(b.get("time")) and a["time"] != b["time"]
            and a.get("date") == b.get("date")
            and normalize_title(a.get("title")) == normalize_title(b.get("title"))
            and venue_key(a.get("community")) == venue_key(b.get("community")))


def split_second_showings(events):
    """Set aside a source's LATER showings of one event on one night, so the dedupe
    chain can't fold them into the first (2026-11-28). QED runs a 6pm and a 9:15pm
    open mic, each its own `?event=` ticket on one product page; three different
    passes (title+date+venue, title+date, primary-title) each merged the late show.

    A row is a second showing when an earlier row has the same venue, title, date
    and source page (source_url minus its query string) but a different known start
    time. Requiring the SAME page is the safety: a curated 7:00 row and a scraped
    7:30 copy come from different sources and still go through dedupe as before.
    The first showing stays in `main` and absorbs any aggregator copy; refresh adds
    `extras` back after the chain. Returns (main, extras)."""
    groups, main, extras = {}, [], []
    for e in events:
        page = (e.get("source_url") or "").split("?")[0]
        t = e.get("time")
        if not (page and t and e.get("date")):
            main.append(e)
            continue
        k = (venue_key(e.get("community")), normalize_title(e.get("title")), e["date"], page)
        times = groups.setdefault(k, [])
        if times and t not in times:
            extras.append(e)
        else:
            main.append(e)
        if t not in times:
            times.append(t)
    return main, extras


def _ranks_differ(a, b):
    """True when both events carry a source rank (`_src_rank`, the position of the
    source in sources.json order, curated `manual_events` at -1; stamped by
    refresh.py, stripped before the artifact is written) and the ranks differ —
    i.e. the two copies came from different sources and source order can decide."""
    ra, rb = a.get("_src_rank"), b.get("_src_rank")
    return isinstance(ra, int) and isinstance(rb, int) and ra != rb


def dedupe_subset(events, report=None):
    """Venue-scoped subset-title collapse. Within the SAME geo-normalized venue, date,
    and a close time, drop an event whose significant title tokens are a subset of
    another's — an aggregator's truncated copy of the venue's fuller title (e.g.
    events.qns.com 'Summer Spin' vs MoMI's own 'Summer Spin Series' at MoMI, same day
    + noon). Keeps the FULLER title. Venue+date+time-scoped and subset-only, so it
    never merges across venues or two genuinely different events (that share no
    subset relation).

    Tokens come from the VENUE-SUFFIX-STRIPPED title (`strip_venue_suffix`): inside a
    venue-scoped bucket the venue's own name is noise, and a curator that titles the
    event after the place ('Outdoor Cinema at Socrates Sculpture Park') would otherwise
    contribute {socrates} and lose the subset relation to the venue's own fuller
    'Outdoor Cinema: Bouchra' ({outdoor, cinema, bouchra}). Strictly additive — it only
    removes a tail that NAMES this bucket's venue. Deliberately NOT `normalize_title(...,
    strip_subtitle=True)`: dropping a '| tagline' would make 'Movie Night | Horror' and
    'Movie Night | Comedy' identical token sets and merge two real screenings.

    Also collapses a community's generic 'Worship Service' placeholder card against a
    specific-named service at the same venue+date+time (e.g. Astoria Community Church's
    calendar widget keeps a standing weekly 'Worship Service' card alongside a themed
    Sunday's own card, 'Lessons and Carols Service', both 2026-12-13 10:30). The titles
    share no subset relation ({worship, service} vs {lessons, carols, service}), so the
    token check alone misses it; gated on the EXACT normalized phrase 'worship service'
    (not a prefix/substring) so a real event merely mentioning it in a longer name is
    untouched. The specific card always wins, regardless of token count.

    **Provenance tie-break (2026-12-15).** When the two copies come from DIFFERENT
    sources (both carry a `_src_rank` and the ranks differ), the earlier source wins
    regardless of which title is fuller — the same source-ORDER authority rule
    `dedupe_title_date` applies, so a venue's own listing beats an aggregator's copy
    that happens to have the longer title (CODE Astoria's own NYE page lost to
    events.qns.com's copy on 2026-12-15 and needed a hand-written `dupe_supersedes`).
    Copies from the same source, or without a rank (direct callers, carried-forward
    events), still keep the fuller title."""
    def toks(ev):
        return significant_tokens(strip_venue_suffix(ev.get("title"), ev.get("community")))

    def is_placeholder(ev):
        return normalize_title(ev.get("title")) == "worship service"

    out, buckets = [], {}
    for e in events:
        vkey = (venue_key(e.get("community")), e.get("date"))
        et = toks(e)
        bucket = buckets.setdefault(vkey, [])
        hit = next((k for k in bucket
                    if times_close(e.get("time"), k.get("time"))
                    and ((et and toks(k) and (et <= toks(k) or toks(k) <= et))
                         or is_placeholder(e) != is_placeholder(k))),
                   None)
        if hit is None:
            bucket.append(e)
            out.append(e)
            continue
        if is_placeholder(e) != is_placeholder(hit):
            method = "generic 'Worship Service' placeholder vs specific same-slot service"
            e_fuller = is_placeholder(hit)           # the specific card always wins
        elif _ranks_differ(e, hit):
            # Provenance beats title length across sources: the venue's own listing
            # wins even when an aggregator's copy carries the longer title.
            method = ("subset title, same venue+date+time — kept the earlier "
                      "(more authoritative) source")
            e_fuller = e["_src_rank"] < hit["_src_rank"]
        else:
            method = "subset title, same venue+date+time (aggregator truncation)"
            e_fuller = et > toks(hit)
        if e_fuller:                                  # e is the fuller/specific one → keep e
            if report is not None:
                report.append({"method": method, "dropped": hit, "kept": e})
            out[out.index(hit)] = e
            bucket[bucket.index(hit)] = e
        elif report is not None:                       # keep the existing fuller/specific one
            report.append({"method": method, "dropped": e, "kept": hit})
    return out


def dedupe_fuzzy(events, report=None):
    """Phase-2 fuzzy pass: the SAME real event surfaced by several sources under
    different captions — numeral/descriptor variance a venue + an aggregator produce,
    e.g. 'Friday the 13th Part 2 Screening' vs 'Friday the 13th Part II | 45th
    Anniversary' at SingleCut the same night (Arabic vs Roman + different tagline, so
    neither the exact key nor the subset pass catches it). Collapse two events at the
    SAME geo-normalized venue + date + close time whose significant title tokens
    overlap strongly: **≥3 shared tokens AND the smaller title ≥60% contained**.
    Keeps the fuller title. The triple guard (same venue+date+time) plus the ≥3-shared
    floor keeps it from merging two genuinely different simultaneous events (e.g.
    'Kids Art Class' vs 'Kids Music Class' share only {kids, class})."""
    out, buckets = [], {}
    for e in events:
        vkey = (venue_key(e.get("community")), e.get("date"))
        et = significant_tokens(e.get("title"))
        bucket = buckets.setdefault(vkey, [])
        hit = None
        for k in bucket:
            shared = et & significant_tokens(k.get("title"))
            smaller = min(len(et), len(significant_tokens(k.get("title")))) or 1
            if (times_close(e.get("time"), k.get("time"))
                    and len(shared) >= 3 and len(shared) >= 0.6 * smaller):
                hit = k
                break
        if hit is None:
            bucket.append(e)
            out.append(e)
            continue
        method = "fuzzy: same venue+date+time, strong title overlap"
        if len(et) > len(significant_tokens(hit.get("title"))):
            if report is not None:
                report.append({"method": method, "dropped": hit, "kept": e})
            out[out.index(hit)] = e
            bucket[bucket.index(hit)] = e
        elif report is not None:
            report.append({"method": method, "dropped": e, "kept": hit})
    return out


# A trailing "Main Title — / – / : / | Subtitle". Needs a SPACE after the separator,
# so a time like "7:30" is never split. Used only by dedupe_primary's key.
_SUB_SEP = re.compile(r"\s*[—–:|]\s.*$")


def dedupe_primary(events, report=None):
    """Cross-venue collapse of the SAME event listed with vs. without a subtitle: two
    same-DATE events whose subtitle-stripped titles have IDENTICAL significant tokens,
    with **≥3** of them. The ≥3-distinctive-word floor means only specific multi-word
    names qualify — generic titles ('Trivia', 'Astoria Night Market') fall below it and
    never merge, and two DIFFERENTLY-named events can't merge at all (the token sets
    must be equal). Keeps the fuller title. E.g. a book group's own 'Astoria Feminist
    Book Group — Women Without Men' folds onto a venue calendar's bare 'Astoria Feminist
    Book Group' on the same night. Unlike dedupe_subset/fuzzy this is venue-agnostic, so
    it catches a group's event listed by both the group and its host venue.
    ACROSS venues the two start times must also be present and within an hour
    (`_primary_times_ok`): 'night' is a stopword, so 'Halloween Costume Party' at one
    bar at 21:00 and 'Halloween Costume Party Night' at another at 18:00 key the same
    and are two parties. A missing time is not evidence here, so it does not merge
    cross-venue (the reverse of `times_close`'s wildcard). Same venue, no time check.

    Second, narrower branch: a cross-venue SUBSET title at the SAME exact start minute.
    One copy's full-title significant tokens are a subset of the other's, the smaller
    set has **>=4** tokens, and both times are present and identical. That is the host
    venue and the organizer (or two posts by one account) labelling the location
    differently: QPL Broadway's 'Queens World First Amendment Film and Arts Festival:
    Queens Memory Listening Tour' vs the festival's own Eventbrite 'QW First Amendment
    ...' at 11:00 (2026-11-13), or 'Walking Queens Third Annual Spooky Strut' at
    Hashtag Cafe vs '3rd Annual Walking Queens Spooky Strut' listing the whole route
    (2026-10-27). The floor is 4, not 3, because cross-venue there is no venue guard:
    'Halloween Costume Party' at one bar and 'Halloween Costume Party Contest' at another
    at 21:00 are two parties. Keeps the fuller title, like the equality branch."""
    out, by, slots = [], {}, {}
    for e in events:
        pt = significant_tokens(_SUB_SEP.sub("", e.get("title") or ""))
        if len(pt) < 3:
            out.append(e)
            continue
        key = (e.get("date"), frozenset(pt))
        hit = next((k for k in by.get(key, ()) if _primary_times_ok(e, k)), None)
        method = "same primary title (subtitle-stripped), same date"
        if hit is None:
            hit = _primary_subset_hit(e, slots.get((e.get("date"), e.get("time")), ()))
            method = "subset title (>=4 tokens), any venue, same date + exact minute"
        if hit is None:
            by.setdefault(key, []).append(e)
            if e.get("time"):
                slots.setdefault((e.get("date"), e.get("time")), []).append(e)
            out.append(e)
            continue
        if len(significant_tokens(e.get("title"))) > len(significant_tokens(hit.get("title"))):
            if report is not None:
                report.append({"method": method, "dropped": hit, "kept": e})
            out[out.index(hit)] = e
            for bucket in list(by.values()) + list(slots.values()):
                bucket[:] = [k for k in bucket if k is not hit]
            by.setdefault(key, []).append(e)
            if e.get("time"):
                slots.setdefault((e.get("date"), e.get("time")), []).append(e)
        elif report is not None:
            report.append({"method": method, "dropped": e, "kept": hit})
    return out


def _primary_times_ok(a, b):
    """dedupe_primary's equality-branch time guard. Same venue: always (two listings
    of one name at one venue on one date are one event). Different venues: both start
    times present and within 60 minutes. Stricter than `times_close`, which treats a
    missing time as a wildcard: across venues the time is the only evidence besides
    the title, so a missing one keeps the pair apart."""
    if venue_key(a.get("community")) == venue_key(b.get("community")):
        return True
    return bool(a.get("time") and b.get("time")) and times_close(a["time"], b["time"])


def _primary_subset_hit(e, candidates):
    """dedupe_primary's subset branch: the first same-slot candidate whose full-title
    significant tokens and e's are in a subset relation, the smaller set >=4 tokens.
    Callers bucket by (date, time), so both times are present and identical."""
    if not e.get("time"):
        return None
    et = significant_tokens(e.get("title"))
    for k in candidates:
        kt = significant_tokens(k.get("title"))
        small, big = (et, kt) if len(et) <= len(kt) else (kt, et)
        if len(small) >= 4 and small <= big:
            return k
    return None


# Confidence tiers scraper modules tag an event with (normalize.py's event constructor
# defaults to "medium"); a LAST-resort tie-break below, after the social-permalink
# check — an IG post can carry "high" confidence too (the extraction itself was
# clean), so confidence alone can't tell an organizer's own feed from a venue's
# repost of it. An unrecognized/missing value is treated as "medium".
_CONFIDENCE_RANK = {"high": 2, "medium": 1, "low": 0}


def dedupe_presenter_listing(events, report=None):
    """Cross-venue collapse of a HOST VENUE listing a visiting series under the
    series' own NAME, against the series' own listing of that night: the Ditty's
    monthly-events page says 'Astoria Horror Club' at 19:00 on 10/12 while the club's
    own site says 'The Descent (2005)' at The Ditty, 19:00. The two titles share
    nothing, so no token pass can see it; the bridge is that the host's TITLE is the
    other event's COMMUNITY. Guarded three ways so it can't fold two real events:
      - the host's normalized title equals the presenter's normalized community name
        exactly, and that name is >=2 words (a bare 'Trivia' or 'Yoga' never matches);
      - same date AND the same exact start minute (both times required);
      - the presenter's own event is located AT the host venue (the host's venue key
        appears as whole words in the presenter's location).
    The host's generic copy is dropped; the presenter's specific title survives.

    SECOND, independent bridge (2026-12-03): two different ORGANIZERS cross-post one
    happening and each one's title names the OTHER's community — Astoria Trash Club's
    own calendar feed lists 'Viva - clean up' (community 'Astoria Trash Club') while
    the host venue's own Instagram post is 'Astoria Trash Club Cleanup' (community
    'VIVA'), both 2026-12-06 15:00. No single-direction bridge sees this (the host's
    title isn't the presenter's community verbatim, nor vice versa), so this checks a
    significant-token overlap in BOTH directions instead: event a's title names event
    b's community, AND event b's title names event a's community. Requiring BOTH
    directions is the safety rail — a one-sided mention (an aggregator naming a host
    venue the venue never names back) does not qualify, and is left to
    dedupe_primary/prefer_primary_over_curator. Same date + exact minute, cross-venue,
    like the bridge above. Keeps the copy whose `source_url` is NOT a social permalink
    (Astoria Trash Club's Google Calendar feed over VIVA's Instagram repost) — both
    sides can carry "high" `confidence` (the IG extraction itself was clean), so that
    field alone can't tell the organizer's own feed from a venue's repost of it, and
    is only a later tie-break; a tie after both keeps the fuller title, same as every
    other pass here."""
    slots = {}
    for e in events:
        if e.get("date") and e.get("time"):
            slots.setdefault((e["date"], e["time"]), []).append(e)
    drop, methods = {}, {}
    for evs in slots.values():
        if len(evs) < 2:
            continue
        for host in evs:
            name = normalize_title(host.get("title"))
            hv = venue_key(host.get("community"))
            if len(name.split()) < 2 or len(hv) < 4:
                continue
            for pres in evs:
                if pres is host or id(pres) in drop or id(host) in drop:
                    continue
                if venue_key(pres.get("community")) == hv:
                    continue
                if normalize_title(pres.get("community")) != name:
                    continue
                if f" {hv} " not in f" {venue_key(pres.get('location'))} ":
                    continue
                drop[id(host)] = pres
                methods[id(host)] = ("host venue lists the presenting series by name, "
                                      "same date + time, presenter located at host")
        for i, a in enumerate(evs):
            if id(a) in drop:
                continue
            for b in evs[i + 1:]:
                if id(b) in drop or id(a) in drop:
                    continue
                if venue_key(a.get("community")) == venue_key(b.get("community")):
                    continue
                ca, cb = significant_tokens(a.get("community")), significant_tokens(b.get("community"))
                ta, tb = significant_tokens(a.get("title")), significant_tokens(b.get("title"))
                if not (ca and cb and (ta & cb) and (tb & ca)):
                    continue
                sa = bool(_SOCIAL_PERMALINK.search(a.get("source_url") or ""))
                sb = bool(_SOCIAL_PERMALINK.search(b.get("source_url") or ""))
                if sa != sb:
                    hi, lo = (b, a) if sa else (a, b)
                else:
                    ra = _CONFIDENCE_RANK.get(a.get("confidence"), 1)
                    rb = _CONFIDENCE_RANK.get(b.get("confidence"), 1)
                    if ra != rb:
                        hi, lo = (a, b) if ra > rb else (b, a)
                    else:
                        hi, lo = ((a, b) if len(a.get("title") or "") >= len(b.get("title") or "")
                                  else (b, a))
                drop[id(lo)] = hi
                methods[id(lo)] = ("mutual cross-post: each title names the other's "
                                    "community (same date + time)")
    if report is not None:
        for e in events:
            if id(e) in drop:
                report.append({"method": methods[id(e)], "dropped": e, "kept": drop[id(e)]})
    return [e for e in events if id(e) not in drop]


# A social PERMALINK (one post = one happening), as opposed to a shared calendar/
# listing URL that many distinct events reuse — the distinction dedupe_same_source
# relies on to stay safe. An IG post can't be two different events at one venue+time;
# a museum's single ical URL (reused by all its films) can, so it's excluded.
_SOCIAL_PERMALINK = re.compile(r"(?:instagram\.com/(?:p|reel)/|facebook\.com/events/)", re.I)


def dedupe_same_source(events, report=None):
    """Collapse two events from the SAME social post at the SAME venue, date, AND time —
    extraction variants of one event (e.g. an IG post the parser read two ways: 'Astoria
    Trash Club Clean-Up + Movie at Stuart Cinema' and 'Cleanup + The Odyssey screening at
    Stuart Cinema', same `source_url`, same 11:00). Same post alone isn't enough — a 'top
    picks' roundup lists many events — so we key on (source_url, date, time, venue), which
    a single post can't repeat for two genuinely different events. Restricted to social
    PERMALINKS: a shared calendar URL (MoMI's ical reuses one url for every film) is NOT a
    per-event permalink, so two same-time screenings there must not merge. Keeps the fuller title.
    A MISSING time on both sides (e.g. 'Halloweekend Brunch' / 'Halloweekend Brunch (Sunday)',
    same permalink, no posted time) still needs to match, so a null `time` is allowed into the
    key too — but then title similarity (a shared significant token) is required as the safety
    rail, since venue+date alone no longer pins a single instant and a roundup CAN name two
    different untimed happenings at one venue on one day."""
    out, by = [], {}
    for e in events:
        su, t, d = e.get("source_url"), e.get("time"), e.get("date")
        if not (su and d and _SOCIAL_PERMALINK.search(su)):
            out.append(e)
            continue
        key = (su, d, t, venue_key(e.get("community")))
        hit = by.get(key)
        if hit is None:
            by[key] = e
            out.append(e)
            continue
        if t is None and not (significant_tokens(e.get("title")) & significant_tokens(hit.get("title"))):
            out.append(e)
            continue
        method = "same source post + venue + date + time"
        if len(e.get("title") or "") > len(hit.get("title") or ""):
            if report is not None:
                report.append({"method": method, "dropped": hit, "kept": e})
            out[out.index(hit)] = e
            by[key] = e
        elif report is not None:
            report.append({"method": method, "dropped": e, "kept": hit})
    return out


def dedupe_same_account(events, report=None):
    """Collapse two events the SAME IG account posted for the SAME happening in DIFFERENT
    posts — same venue, date, AND exact time, but distinct permalinks (so dedupe_same_source's
    per-permalink key misses them). e.g. @astoriatrashclub announced one Olia cleanup twice:
    'Astoria Trash Club — Pick Up Trash, Pick Up Friends!' and 'Astoria Trash Club Cleanup:
    Olia', both Olia @ 15:00. Their titles share only {trash} once stopwords drop
    'astoria'/'club', far below the >=3 fuzzy floor, so only the provenance catches it.
    Keys on the internal `_ig_source` handle (set by igevents.py, stripped before the
    artifact is written), scoped like dedupe_same_source: (account, date, EXACT time, venue).
    The exact-minute + same-venue guard is the safety rail — one account can't run two
    genuinely different events at one venue on the same minute (a roundup account lists
    different venues/times), so this never collapses distinct events. Keeps the fuller title."""
    out, by = [], {}
    for e in events:
        acct, t, d = e.get("_ig_source"), e.get("time"), e.get("date")
        if not (acct and t and d):
            out.append(e)
            continue
        key = (acct, d, t, venue_key(e.get("community")))
        hit = by.get(key)
        if hit is None:
            by[key] = e
            out.append(e)
            continue
        method = "same IG account + venue + date + exact time"
        if len(e.get("title") or "") > len(hit.get("title") or ""):
            if report is not None:
                report.append({"method": method, "dropped": hit, "kept": e})
            out[out.index(hit)] = e
            by[key] = e
        elif report is not None:
            report.append({"method": method, "dropped": e, "kept": hit})
    return out


def dedupe_curators(events, curators, report=None):
    """Collapse the SAME happening listed by TWO DIFFERENT curator roundups.

    ig-parser reads several curator accounts (We Heart Astoria, Astoria Live) that each
    post a daily "what's on in Astoria" roundup. When two of them cover the same event,
    each LLM-paraphrases the title its own way ("Free yoga class with @astoria.yoga" vs
    "Yoga at Socrates with Astoria Yoga"), so the shared significant tokens fall below
    the >=3 fuzzy floor and it ships twice. Neither copy is authoritative — both merely
    re-post — so unlike prefer_primary_over_curator there is no primary to prefer; keep
    the fuller title.

    Same guard as dedupe_same_account and prefer_primary_over_curator: same venue + date
    + EXACT minute + a name bridge (>=2 shared significant tokens OR a run-together
    multi-word name). Two roundups only collide on venue+exact-minute when describing one
    event — a busy venue's two genuinely different same-minute events share no name, so
    the bridge requirement is what keeps them split. Scoped to DIFFERENT curator accounts;
    two posts from the SAME account are dedupe_same_account's job.

    `curators` is a set of handles (no '@')."""
    curators = {c.lstrip("@").lower() for c in (curators or [])}
    if not curators:
        return events
    buckets = {}
    for e in events:
        if e.get("_ig_source") in curators and e.get("date") and e.get("time"):
            buckets.setdefault((venue_key(e.get("community")), e["date"], e["time"]),
                               []).append(e)
    drop = set()
    for group in buckets.values():
        if len(group) < 2:
            continue
        for i, a in enumerate(group):
            if id(a) in drop:
                continue
            for b in group[i + 1:]:
                if id(b) in drop or b.get("_ig_source") == a.get("_ig_source"):
                    continue          # same account — dedupe_same_account's job
                if (len(significant_tokens(a.get("title")) & significant_tokens(b.get("title"))) < 2
                        and not fused_match(a.get("title"), b.get("title"))):
                    continue          # no name bridge — two different same-minute events
                # keep the fuller title; drop the shorter of the two curator copies
                hi, lo = ((a, b) if len(a.get("title") or "") >= len(b.get("title") or "")
                          else (b, a))
                drop.add(id(lo))
                if report is not None:
                    report.append({"method": "two curator roundups (same venue+date+time)",
                                   "dropped": lo, "kept": hi})
                if lo is a:
                    break             # a is gone; stop pairing it
    return [e for e in events if id(e) not in drop]


def prefer_primary_over_curator(events, curators, report=None):
    """Drop a CURATOR account's copy of an event the host group posted itself.

    ig-parser reads both curator accounts (We Heart Astoria, Astoria Live — which
    re-post other people's events) and primary accounts (a venue or group posting its
    own). When both cover the same happening, the curator's LLM-extracted title is
    usually a paraphrase, so token overlap falls below the >=3 auto-merge floor and
    the event ships twice ("Astoria Zine Club x Journal Club Meetup" vs "Zine-making
    meetup at 31st Ave Open Street" — only {zine, meetup} in common).

    The extra evidence here is PROVENANCE, not similarity: one copy is from an account
    that re-posts, at the identical venue, date, and MINUTE as the group's own post. So
    a lower bar (>=2 shared significant tokens) is justified where it would not be for
    two arbitrary titles. The exact-minute requirement is what keeps a busy venue (an
    open street hosting yoga AND a zine club) from collapsing — different events there
    share no tokens and rarely start on the same minute.

    `curators` is a set of handles (no '@'). Keeps the primary copy, whose provenance
    points at the horse's mouth, even when the curator's title is longer."""
    curators = {c.lstrip("@").lower() for c in (curators or [])}
    if not curators:
        return events
    buckets = {}
    for e in events:
        if e.get("date") and e.get("time"):
            buckets.setdefault((venue_key(e.get("community")), e["date"], e["time"]),
                               []).append(e)
    drop = set()
    for group in buckets.values():
        if len(group) < 2:
            continue
        for cur in group:
            if cur.get("_ig_source") not in curators or id(cur) in drop:
                continue
            for prim in group:
                if prim is cur or id(prim) in drop:
                    continue
                if prim.get("_ig_source") in curators:
                    continue          # both curators — not this pass's job
                # >=2 shared significant tokens, OR a shared run-together multi-word
                # name — a curator that paraphrases AND spells the name solid
                # ("catvideofest", "astoriazineclub") shares zero sig tokens with the
                # spaced primary title, so the token bar alone misses it.
                if (len(significant_tokens(cur.get("title")) & significant_tokens(prim.get("title"))) < 2
                        and not fused_match(cur.get("title"), prim.get("title"))):
                    continue
                drop.add(id(cur))
                if report is not None:
                    report.append({"method": "curator re-post of the group's own event "
                                             "(same venue+date+time)",
                                   "dropped": cur, "kept": prim})
                break
    return [e for e in events if id(e) not in drop]
