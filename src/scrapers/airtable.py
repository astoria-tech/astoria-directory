"""Airtable shared-Interface fetcher — for an org that publishes its calendar as an
Airtable Interface embedded in its own site (31st Ave Open Street), which is
JS-rendered and carries no feed.

Config points at the ORG'S EVENTS PAGE; `type: airtable` is the hint that the page
embeds an Airtable view. Each run reads that page (cached HTTP, no render) and
follows whatever `airtable.com/embed/app…/shr…` iframe it embeds right now, so if
the org swaps its share link we follow it, and if it drops the embed we say so
("no Airtable embed on the page") rather than quietly scraping an abandoned view.
An embed URL works as `url` too, for a source with no page of its own.

No headless browser needed. The embed page's HTML carries a signed `accessPolicy`
(it expires after ~a month, so it's read fresh every run, never stored) naming the
Interface page (`pag…`). One GET to `readForSharedPages` with that policy returns
the page's preloaded query results as JSON: the table schemas (column names,
select-option labels) and the rows the Interface shows — already filtered by the
org's own "upcoming" view, so we take what they publish. That endpoint is
Airtable's internal web-client API, not its documented one: if Airtable changes
it this source goes `error`/`empty`, and rendering the embed headless is the
fallback (it shows the same rows).

Columns are matched by NAME, so a renamed column is a visible break (a note), not
a silent wrong field. Select columns (Airtable stores "Start Time" as a select of
"12:30 PM"-style labels) are resolved through the schema's choices; a date may be
a plain date column or a lookup into a linked "dates" table.

Config: {"type": "airtable", "url": "<the org's events page>",
         "table"?: "Events",
         "columns"?: {"title": "Title", "date": "Date Lookup",
                      "start": "Start Time", "end": "End Time"}}
Events link to `url` (Airtable has no per-event pages); when `url` is a bare
embed they link to the community's own `url` instead.
"""
import json
import re
from datetime import datetime
from urllib.parse import quote

from .normalize import FetchResult, make_event

DEFAULT_COLUMNS = {"title": "Title", "date": "Date Lookup",
                   "start": "Start Time", "end": "End Time"}

_EMBED_RE = re.compile(r"airtable\.com/embed/(app[A-Za-z0-9]{14})/(shr[A-Za-z0-9]{14})")
_POLICY_RE = re.compile(r'"accessPolicy":"((?:[^"\\]|\\.)*)"')
_CLOCK_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?\s*$", re.I)


def _clock(label):
    """'12:30 PM' -> '12:30', '7 pm' -> '19:00'; anything else -> None."""
    m = _CLOCK_RE.match(label or "")
    if not m:
        return None
    h, mins, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
    if not (1 <= h <= 12 and mins < 60):
        return None
    h = h % 12 + (12 if ap == "p" else 0)
    return f"{h:02d}:{mins:02d}"


def _cell(value, column):
    """Flatten one Airtable cell to a plain string (select label, lookup's first
    value, rich text's plain text), or None."""
    if value is None:
        return None
    ctype = column.get("type")
    if ctype in ("select", "multiSelect"):
        choices = (column.get("typeOptions") or {}).get("choices") or {}
        ids = value if isinstance(value, list) else [value]
        names = [choices.get(i, {}).get("name") for i in ids]
        return next((n for n in names if n), None)
    if isinstance(value, dict) and "valuesByForeignRowId" in value:
        order = value.get("foreignRowIdOrder") or list(value["valuesByForeignRowId"])
        vals = [value["valuesByForeignRowId"].get(r) for r in order]
        return next((v for v in vals if v), None)
    if isinstance(value, dict) and "documentValue" in value:
        return "".join(op.get("insert", "") for op in value["documentValue"]
                       if isinstance(op.get("insert"), str)).strip() or None
    if isinstance(value, (str, int, float)):
        return str(value)
    return None


def _date(value):
    """Airtable dates come as ISO ('2026-10-17T00:00:00.000Z' or '2026-10-17').
    A date-only column is stored at UTC midnight, so take the calendar day as-is."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")[:10]).date().isoformat()
    except (AttributeError, ValueError):
        return None


def find_embed(http, url):
    """The Airtable embed URL for `url`: `url` itself if it is one, else the first
    embed iframe on that page. Raises if the page embeds none."""
    m = _EMBED_RE.search(url)
    if m:
        return f"https://airtable.com/embed/{m.group(1)}/{m.group(2)}"
    m = _EMBED_RE.search(http.get_text(url))
    if not m:
        raise ValueError("no Airtable embed on the page (removed or replaced?)")
    return f"https://airtable.com/embed/{m.group(1)}/{m.group(2)}"


def read_shared_page(http, embed_url):
    """Fetch the embed page, then its preloaded data. Returns the `data` dict."""
    html = http.session.get(embed_url, timeout=http.timeout).text
    m = _EMBED_RE.search(embed_url)
    policy = _POLICY_RE.search(html)
    if not (m and policy):
        raise ValueError("embed page carries no accessPolicy "
                         "(Airtable embed layout may have changed)")
    app_id = m.group(1)
    access_policy = json.loads('"' + policy.group(1) + '"')
    # the policy grants read on exactly one Interface page: that's the page to load
    page = next((a["modelIdSelector"] for a in json.loads(access_policy)["allowedActions"]
                 if a.get("modelClassName") == "page"), None)
    if not page:
        raise ValueError("accessPolicy names no Interface page")
    params = {
        "includeDataForPageId": page,
        "shouldIncludeSchemaChecksum": True,
        "expectedPageLayoutSchemaVersion": 26,
        "shouldPreloadQueries": True,
        "shouldPreloadAllPossibleContainerElementQueries": True,
        "urlSearch": "",
        "includePageLayoutTypeInfo": True,
        "includeDataForExpandedRowPageFromQueryContainer": True,
        "includeDataForAllReferencedExpandedRowPagesInLayout": True,
        "navigationMode": "view",
    }
    url = (f"https://airtable.com/v0.3/application/{app_id}/readForSharedPages"
           f"?stringifiedObjectParams={quote(json.dumps(params, separators=(',', ':')))}"
           f"&requestId=req{'0' * 14}&accessPolicy={quote(access_policy)}")
    resp = http.session.get(url, timeout=http.timeout, headers={
        "x-airtable-application-id": app_id,
        "x-requested-with": "XMLHttpRequest",
        "x-time-zone": "America/New_York",
        "x-user-locale": "en",
    })
    resp.raise_for_status()
    return resp.json()["data"]


def parse(data, source):
    """Turn a readForSharedPages `data` dict into (events, note)."""
    cfg = source["fetch"]
    want = {**DEFAULT_COLUMNS, **(cfg.get("columns") or {})}
    table_name = cfg.get("table", "Events")
    link = source.get("url") if _EMBED_RE.search(cfg["url"]) else cfg["url"]

    schema = next((t for t in data.get("tableSchemas") or []
                   if t.get("name") == table_name), None)
    if not schema:
        return [], f"no '{table_name}' table in the shared page"
    by_name = {c["name"]: c for c in schema["columns"]}
    missing = [n for n in (want["title"], want["date"]) if n not in by_name]
    if missing:
        return [], f"columns not found: {', '.join(missing)} (renamed?)"
    cols = {k: by_name.get(n) for k, n in want.items()}

    rows = (((data.get("preloadPageQueryResults") or {}).get("tableDataById") or {})
            .get(schema["id"]) or {}).get("partialRowById") or {}
    if not rows:
        return [], "shared page preloaded 0 rows"

    events, seen = [], set()
    for row in rows.values():
        cells = row.get("cellValuesByColumnId") or {}

        def get(key):
            col = cols.get(key)
            return _cell(cells.get(col["id"]), col) if col else None

        title, day = get("title"), _date(get("date"))
        if not title or not day:
            continue
        ev = make_event(source, title=title, date_=day, time=_clock(get("start")),
                        end=_clock(get("end")), url=link, source_url=link,
                        confidence="high")
        if ev and (day, title.lower()) not in seen:
            seen.add((day, title.lower()))
            events.append(ev)
    return events, None if events else f"{len(rows)} rows, none with a title + date"


def fetch(source, http):
    try:
        data = read_shared_page(http, find_embed(http, source["fetch"]["url"]))
    except Exception as exc:  # noqa: BLE001 — never raise to the refresh loop
        return FetchResult(error=f"airtable: {exc}")
    events, note = parse(data, source)
    if not events:
        return FetchResult(note=note)
    soonest = min(events, key=lambda e: e["date"])
    return FetchResult(events=events, last_activity={
        "date": soonest["date"],
        "summary": f"{len(events)} upcoming event" + ("s" if len(events) != 1 else ""),
        "where": source["fetch"]["url"].split("/")[2],
        "source_url": source["fetch"]["url"],
        "confidence": "high",
    })
