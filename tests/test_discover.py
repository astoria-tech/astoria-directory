"""Regression tests for discover.py's `discovery_denylist` (2026-12-15).

A deleted find leaves no card behind, so name/url dedupe could not stop discovery
re-proposing it: AllEvents' Astoria page was deleted 12-09, 12-10, 12-11 and came
back 12-15. A host on the denylist is now skipped (and named in the prompt), except
for its `allow_paths`. Runs main() end-to-end against a temp file-DB via --from-raw,
so no claude call and no git.
Run: .venv/bin/python tests/test_discover.py
"""
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout

TMP = tempfile.mkdtemp(prefix="test-discover-")
os.environ["ASTORIA_BASE"] = TMP
os.environ["ASTORIA_DATA"] = os.path.join(TMP, "out")
os.environ["ASTORIA_NO_AUTOCOMMIT"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import discover

failures = 0


def check(name, cond):
    global failures
    print(("  ok  " if cond else "  FAIL ") + name)
    if not cond:
        failures += 1


DENY = [{"host": "allevents.in", "allow_paths": ["/org/"],
         "reason": "citywide aggregator", "denied_on": "2026-12-15"}]
REG = {"categories": [{"id": "media", "communities": [
    {"name": "Astoria Music Collective", "url": "https://allevents.in/org/astoria-music-collective/1"}]},
    {"id": "arts", "communities": []}],
    "discovery_denylist": DENY}

# --- denied_by: host + subdomains denied, allow_paths and other hosts pass ------
check("denylisted host is denied", discover.denied_by(REG, "https://allevents.in/astoria") is DENY[0])
check("www. and subdomains are denied too",
      discover.denied_by(REG, "https://www.allevents.in/astoria-queens") is DENY[0]
      and discover.denied_by(REG, "https://m.allevents.in/astoria") is DENY[0])
check("an allow_paths prefix passes", discover.denied_by(REG, "https://allevents.in/org/new-group/9") is None)
check("a different host passes", discover.denied_by(REG, "https://notallevents.in/astoria") is None)
check("no denylist key -> nothing denied", discover.denied_by({"categories": []}, "https://allevents.in/x") is None)

# --- the prompt tells the model up front, so it doesn't spend a find slot -------
prompt = discover.build_prompt(REG)
check("prompt lists the rejected host", "ALREADY REJECTED" in prompt and "allevents.in" in prompt)
check("prompt names the allowed paths", "/org/" in prompt)

# --- main() end to end: the denied find is skipped, the real one is added -------
os.makedirs(os.environ["ASTORIA_DATA"], exist_ok=True)
with open(os.path.join(TMP, "sources.json"), "w", encoding="utf-8") as fh:
    json.dump(REG, fh)
raw = json.dumps([
    {"name": "AllEvents — Astoria", "url": "https://allevents.in/astoria", "category": "media"},
    {"name": "New Organizer", "url": "https://allevents.in/org/new-organizer/42", "category": "arts"},
    {"name": "Real Gallery", "url": "https://realgallery.example/events", "category": "arts"},
])
with open(discover.DISCOVER_RAW, "w", encoding="utf-8") as fh:
    fh.write(raw)
sys.argv = ["discover.py", "--from-raw"]
with redirect_stdout(io.StringIO()):
    discover.main()
with open(os.path.join(TMP, "sources.json"), encoding="utf-8") as fh:
    names = {c["name"] for cat in json.load(fh)["categories"] for c in cat["communities"]}
with open(os.path.join(TMP, "candidates.json"), encoding="utf-8") as fh:
    rec = json.load(fh)[-1]
check("denied find is NOT added", "AllEvents — Astoria" not in names)
check("an allowed /org/ page on the same host IS added", "New Organizer" in names)
check("an unrelated find IS added", "Real Gallery" in names)
check("the skip is logged with its reason",
      any("AllEvents" in s and "denied host allevents.in" in s for s in rec["skipped"]))

if failures:
    print(f"{failures} discover check(s) FAILED")
    sys.exit(1)
print("discover denylist checks passed")
