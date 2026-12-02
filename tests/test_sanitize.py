"""Untrusted scraped text on its way out: event links are scheme-checked once in
make_event, and the RSS/iCal feeds drop the control characters that would make a
feed unparseable. Offline."""
import datetime
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from pagegen.icsfeed import build_ics
from pagegen.rssfeed import build_rss
from scrapers.normalize import make_event
from scrapers.util import strip_xml_invalid


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


SRC = {"name": "Grove34", "_community": "Grove34", "_category": "arts",
       "url": "https://grove34.com/events"}

# --- make_event: one central scheme check -----------------------------------
ev = make_event(SRC, title="Show", date_="2099-07-24", url="https://grove34.com/e/1")
check("a safe url is kept", ev["url"] == "https://grove34.com/e/1"
      and ev["source_url"] == "https://grove34.com/e/1")

ev = make_event(SRC, title="Show", date_="2099-07-24", url="javascript:alert(1)")
check("an unsafe url falls back to the source's own url, like a missing one",
      ev["url"] == "https://grove34.com/events" and ev["source_url"] == "https://grove34.com/events")

ev = make_event(SRC, title="Show", date_="2099-07-24", url="https://grove34.com/e/1",
                source_url="data:text/html,<script>x</script>")
check("an unsafe source_url falls back to the event url",
      ev["source_url"] == "https://grove34.com/e/1")

bad_src = {**SRC, "url": "javascript:void(0)"}
ev = make_event(bad_src, title="Show", date_="2099-07-24", url="vbscript:x")
check("unsafe everywhere -> no url at all (None), never the unsafe string",
      ev["url"] is None and ev["source_url"] is None)

ev = make_event(SRC, title="Show", date_="2099-07-24", url="/\\evil.test/x")
check("a backslash path is not passed off as site-relative",
      ev["url"] == "https://grove34.com/events")

# --- control characters ------------------------------------------------------
check("strip_xml_invalid drops C0 controls but keeps tab/newline",
      strip_xml_invalid("a\x00b\x08c\x0bd\x0ce\x1ff\tg\nh\ri") == "abcdef\tg\nh\ri")
check("strip_xml_invalid tolerates None", strip_xml_invalid(None) == "")

hostile = [{"date": "2099-07-24", "time": "19:30", "title": "Bad\x0b Title\x00",
            "community": "Grove\x1f34", "location": "31-83 34th St\x08",
            "url": "https://grove34.com/e/1\x0c", "category": "arts"}]
rss = build_rss(hostile, datetime.date(2099, 7, 1))
try:
    root = ET.fromstring(rss)
    parsed = True
except ET.ParseError:
    parsed = False
check("the RSS feed still parses with control chars in every text field", parsed)
item = root.find("channel/item")
check("the RSS title is cleaned", item.findtext("title") == "Bad Title")
check("the RSS link is cleaned", item.findtext("link") == "https://grove34.com/e/1")

ics = build_ics(hostile, datetime.date(2099, 7, 1)).decode()
check("the iCal feed carries no C0 control characters",
      not any(ord(c) < 32 and c not in "\r\n\t" for c in ics))
check("the iCal summary is cleaned", "SUMMARY:Bad Title" in ics)

print("\nall sanitize tests passed")
