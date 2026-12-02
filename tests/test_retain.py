"""Tests for the carry-forward of already-started events (scrapers/retain.py).

Sources like Meetup and Squarespace delist an event the moment it starts, and the
refresh rebuilds from scratch, so without memory a 10 AM event vanished from the
calendar at the 12:15 run. `retain_started` keeps what the PREVIOUS artifact had,
but only for events that have already started (an event that disappears BEFORE its
start is treated as cancelled) and only for a rolling window of days.
Run: .venv/bin/python tests/test_retain.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.normalize import apply_dupe_supersedes
from scrapers.retain import merge_retained, retain_started

NOW = datetime.datetime(2026, 9, 7, 15, 30)  # a Monday, mid-afternoon


def ev(title, date, time=None, community="Q.E.D. Astoria", **extra):
    e = {"title": title, "community": community, "date": date, "time": time}
    e.update(extra)
    return e


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


def titles(events):
    return [e["title"] for e in events]


# --- the core rule: started + missing → kept; not started + missing → dropped ----
prev = [ev("Toddler Tunes", "2026-09-07", "10:00"),
        ev("Spelling Bee", "2026-09-07", "19:30")]
got = retain_started(prev, [], NOW, days=7)
check("an event that already started today and vanished from its source is retained",
      titles(got) == ["Toddler Tunes"])
check("an event that vanished BEFORE its start time is dropped (treated as cancelled)",
      "Spelling Bee" not in titles(got))
check("retained events are marked retained=True",
      got[0].get("retained") is True)
check("retention returns copies, never mutating the previous artifact",
      "retained" not in prev[0])

# --- start-time boundaries -------------------------------------------------------
got = retain_started([ev("Exactly now", "2026-09-07", "15:30")], [], NOW)
check("an event starting exactly now counts as started", titles(got) == ["Exactly now"])
got = retain_started([ev("All day", "2026-09-07", None)], [], NOW)
check("a timeless (all-day) event on today counts as started once its day arrives",
      titles(got) == ["All day"])
got = retain_started([ev("Late last night", "2026-09-06", "23:00")], [], NOW)
check("an event dated before today is started regardless of its clock time",
      titles(got) == ["Late last night"])
got = retain_started([ev("Tomorrow early", "2026-09-08", "06:00")], [], NOW)
check("a future-dated event is never retained", got == [])

# --- rolling window --------------------------------------------------------------
got = retain_started([ev("Week ago", "2026-08-31", "19:00"),
                      ev("Eight days ago", "2026-08-30", "19:00")], [], NOW, days=7)
check("an event 7 days back is still within the rolling window", "Week ago" in titles(got))
check("an event 8 days back has aged out", "Eight days ago" not in titles(got))

# --- fresh copies win ------------------------------------------------------------
fresh = [ev("Toddler Tunes", "2026-09-07", "10:15")]
got = retain_started([ev("Toddler Tunes", "2026-09-07", "10:00")], fresh, NOW)
check("an event the source still lists is NOT duplicated from memory", got == [])
fresh = [ev("Figure Drawing", "2026-09-07", "10:00", community="Focal Point Beer Co.")]
got = retain_started([ev("Figure Drawing at Focal Point", "2026-09-07", "10:00",
                         community="Focal Point Beer Co.")], fresh, NOW)
check("matching uses the normalized dedupe title (venue suffix stripped)", got == [])
fresh = [ev("Toddler Tunes", "2026-09-08", "10:00")]
got = retain_started([ev("Toddler Tunes", "2026-09-07", "10:00")], fresh, NOW)
check("the same title on a DIFFERENT date is a different event — today's is retained",
      titles(got) == ["Toddler Tunes"])

# --- chaining + what's ignored -----------------------------------------------------
got = retain_started([ev("Carried before", "2026-09-05", "19:00", retained=True)], [], NOW)
check("a previously-retained event keeps being carried until it ages out",
      titles(got) == ["Carried before"] and got[0]["retained"] is True)
got = retain_started([{"title": "Weekly Trivia", "community": "Bar",
                       "recurring": {"freq": "weekly", "byday": "TU"}}], [], NOW)
check("recurring rules (no date) are ignored — they are always republished anyway",
      got == [])
got = retain_started([ev("Bad date", "not-a-date", "19:00"), ev("No date", None)], [], NOW)
check("malformed or missing dates are skipped, not crashed on", got == [])

# --- interaction with dupe_supersedes (refresh.py's post-retain re-apply) -------
# A previous artifact served BOTH copies of a since-superseded duplicate (as it
# would right before the supersede rule was added). This run's fresh `dated` only
# has the keeper (apply_dupe_supersedes already ran once, upstream). The deferred
# copy has, by NOW, already started — so retain_started resurrects it purely on
# staleness grounds, with no idea a supersede rule exists.
supersedes = [{"keep": {"community": "The Bonnie Bar"},
              "defer": {"community": "Sweet Afton / The Bonnie", "title_contains": "Citi Field"}}]
prev_dup = [ev("Brunch & Citi Field Big Day Out", "2026-09-07", "12:00", community="The Bonnie Bar"),
            ev("Brunch & Citi Field", "2026-09-07", "12:00", community="Sweet Afton / The Bonnie")]
fresh_kept = [ev("Brunch & Citi Field Big Day Out", "2026-09-07", "12:00", community="The Bonnie Bar")]
retained = retain_started(prev_dup, fresh_kept, NOW, days=7)
check("retain_started alone resurrects the deferred copy (it has no supersede knowledge)",
      "Brunch & Citi Field" in titles(retained))
reapplied = apply_dupe_supersedes(fresh_kept + retained, supersedes)
check("re-applying dupe_supersedes after the retain-merge drops the resurrected copy again",
      titles(reapplied) == ["Brunch & Citi Field Big Day Out"])

# --- a fresh curator re-post vs the venue's own carried-forward listing ---------
# MoMI's ical delists "Carnival of Souls" at its 3 PM start; We Heart Astoria's
# roundup posted that morning still lists it as "Carnival of Souls (screening)".
# The titles differ, so retain_started carries MoMI's copy back, and the merge used
# to publish both for the rest of the day.
momi = "Museum of the Moving Image"
prev_momi = [ev("Carnival of Souls", "2026-09-07", "15:00", community=momi,
                url="https://movingimage.org/event/carnival-of-souls/")]
fresh_cur = [ev("Carnival of Souls (screening)", "2026-09-07", "15:00", community=momi,
                _ig_source="weheartastoria"),
             ev("Henson Exhibition Guided Tours", "2026-09-07", "15:00", community=momi,
                _ig_source="weheartastoria")]
retained = retain_started(prev_momi, fresh_cur, NOW, days=7)
check("the venue's delisted listing is carried forward (title differs from the re-post)",
      titles(retained) == ["Carnival of Souls"])
merged = merge_retained(fresh_cur, retained, curators=["weheartastoria"])
check("merge_retained drops the curator re-post in favour of the venue's own listing",
      "Carnival of Souls (screening)" not in titles(merged)
      and "Carnival of Souls" in titles(merged))
check("...but keeps an unrelated same-minute curator event at that venue",
      "Henson Exhibition Guided Tours" in titles(merged))
merged = merge_retained(fresh_cur, retained, curators=[])
check("with no curators declared, nothing extra is merged",
      len(merged) == 3)

print("\nall retain tests passed")
