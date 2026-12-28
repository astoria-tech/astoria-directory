"""Regression tests for the Phase-1 dedupe upgrades (normalize.py):
  - venue-suffix-aware event_key (collapses "… at <venue>" against the same event),
  - suppress_recurring_dups (a dated event folds into a covering recurring rule),
  - and the SAFETY rails (never merge across venues, never over-strip a meaningful
    "at X" title).
Run: .venv/bin/python tests/test_dedupe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from scrapers.normalize import (
    dedupe,
    dedupe_curators,
    dedupe_fuzzy,
    dedupe_presenter_listing,
    dedupe_primary,
    dedupe_same_account,
    dedupe_same_source,
    dedupe_subset,
    normalize_title,
    prefer_primary_over_curator,
    significant_tokens,
    suppress_recurring_dups,
    venue_key,
)


def ev(title, community, date=None, time=None, recurring=None, source_url=None, confidence=None):
    return {"title": title, "community": community, "date": date, "time": time,
            "recurring": recurring, "source_url": source_url, "confidence": confidence}


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


# --- normalize_title: venue-suffix stripped only when it names the community ----------
check("strip 'at <venue>' when it matches community",
      normalize_title("Garden Party for Disability Pride Month at Access Oasis",
                 "Access Oasis Garden") == "garden party for disability pride month")
check("KEEP 'at <X>' when X is not the venue (no over-strip)",
      normalize_title("Live at the Gantries: Insun Park & Generals",
                 "Gantry Plaza State Park").startswith("live at the gantries"))
check("no community → no suffix strip",
      normalize_title("Yoga at Socrates", None) == "yoga at socrates")

# --- event_key dedupe: Garden Party collapses (same venue+date, suffix differs) --
garden = [
    ev("Garden Party for Disability Pride Month at Access Oasis", "Access Oasis Garden", "2026-07-25", "13:00"),
    ev("Garden Party for Disability Pride Month", "Access Oasis Garden", "2026-07-25", "13:00"),
]
check("Garden Party dedupes to 1", len(dedupe(garden)) == 1)

# --- leading-article strip: "The Jest Kidding!" == "Jest Kidding!" --------------
jest = [
    ev("The Jest Kidding! Comedy Show", "Q.E.D. Astoria", "2026-07-22", "19:30"),
    ev("Jest Kidding! Comedy Show", "Q.E.D. Astoria", "2026-07-22", "19:30"),
]
check("leading 'The' collapses the same show", len(dedupe(jest)) == 1)

# --- SAFETY: two different events at the SAME venue+date stay separate -----------
same_venue = [
    ev("Morning Yoga", "Socrates Sculpture Park", "2026-07-26", "10:00"),
    ev("Evening Sound Bath", "Socrates Sculpture Park", "2026-07-26", "19:00"),
]
check("distinct events at same venue kept", len(dedupe(same_venue)) == 2)

# --- SAFETY: same title at DIFFERENT venues same date stay separate --------------
cross_venue = [
    ev("Trivia Night", "The Bonnie", "2026-07-21", "20:00"),
    ev("Trivia Night", "Lily's Astoria", "2026-07-21", "20:00"),
]
check("same title, different venues kept", len(dedupe(cross_venue)) == 2)

# --- suppress_recurring_dups: dated instance folds into the recurring rule -------
dated = [
    ev("Trivia Tuesday", "The Bonnie", "2026-07-21", "20:00"),
    ev("Standup Comedy", "Q.E.D. Astoria", "2026-07-21", "19:30"),
]
recurring = [
    ev("Trivia Night at The Bonnie", "The Bonnie", time="20:00",
       recurring={"freq": "weekly", "byday": "Tue"}),
]
kept = suppress_recurring_dups(dated, recurring)
check("dated Trivia suppressed by recurring rule",
      not any(e["title"] == "Trivia Tuesday" for e in kept))
check("unrelated dated event kept", any(e["title"] == "Standup Comedy" for e in kept))

# --- SAFETY: recurring at another venue/weekday does NOT suppress ----------------
dated2 = [ev("Trivia Tuesday", "The Bonnie", "2026-07-23", "20:00")]  # Thursday
recurring2 = [ev("Trivia Night at Lily's", "Lily's Astoria", time="20:00",
                 recurring={"freq": "weekly", "byday": "Thu"})]
check("trivia not suppressed by a DIFFERENT venue's rule",
      len(suppress_recurring_dups(dated2, recurring2)) == 1)

# --- subtitle + geo-qualifier: aggregator flyer folds onto the venue's own copy --
# Same screening, two sources: a flyer titles it "… | 45th Anniversary" at
# "SingleCut Beersmiths QNS"; the venue posts a bare title at "SingleCut Beersmiths".
friday13 = [
    ev("Friday the 13th Part II | 45th Anniversary", "SingleCut Beersmiths QNS", "2026-07-22", "19:30"),
    ev("Friday the 13th Part II", "SingleCut Beersmiths", "2026-07-22", "19:30"),
]
check("subtitle + borough-qualifier variants collapse to 1", len(dedupe(friday13)) == 1)
# same venue named three ways by three sources — all key the same
friday13_paren = [
    ev("Friday the 13th Part 2", "SingleCut Beersmiths (@singlecutqns)", "2026-07-22", "19:30"),
    ev("Friday the 13th Part II | 45th Anniversary", "SingleCut Beersmiths QNS", "2026-07-22", "19:30"),
]
check("(@handle) + QNS venue-name variants collapse", len(dedupe_subset(friday13_paren)) == 1)
check("normalize_title drops a '| subtitle' only when asked",
      normalize_title("Foo | Bar", strip_subtitle=True) == "foo" and
      normalize_title("Foo | Bar") == "foo bar")

# --- SAFETY: same primary title, DIFFERENT venues stay separate despite subtitle -
subtitle_cross = [
    ev("Open Mic | Signup 7pm", "The Ditty Bar", "2026-07-24", "19:00"),
    ev("Open Mic | Show 8pm", "Q.E.D. Astoria", "2026-07-24", "20:00"),
]
check("same primary title at different venues NOT merged", len(dedupe(subtitle_cross)) == 2)

# --- dedupe_subset: aggregator truncation folds onto the venue's fuller title ----
spin = [
    ev("Summer Spin Series", "Museum of the Moving Image", "2026-07-25", "12:00"),
    ev("Summer Spin", "Museum of the Moving Image", "2026-07-25", "12:00"),
]
out = dedupe_subset(spin)
check("subset title collapses to 1", len(out) == 1)
check("subset collapse keeps the FULLER title", out[0]["title"] == "Summer Spin Series")
# SAFETY: subset relation but DIFFERENT venues → kept separate
spin_cross = [
    ev("Summer Spin Series", "Museum of the Moving Image", "2026-07-25", "12:00"),
    ev("Summer Spin", "Socrates Sculpture Park", "2026-07-25", "12:00"),
]
check("subset at different venues NOT merged", len(dedupe_subset(spin_cross)) == 2)
# SAFETY: subset relation, same venue+date but times far apart → kept separate
spin_time = [
    ev("Summer Spin Series", "Museum of the Moving Image", "2026-07-25", "12:00"),
    ev("Summer Spin", "Museum of the Moving Image", "2026-07-25", "20:00"),
]
check("subset at same venue but distant times NOT merged", len(dedupe_subset(spin_time)) == 2)
# SAFETY: bilingual titles (share some tokens, neither a subset) → NOT merged
mexfest = [
    ev("MexFest Presents Cuerpxs en Resonancia: Physical Body", "Socrates Sculpture Park", "2026-09-20", "15:00"),
    ev("MexFest presenta Cuerpxs en Resonancia: Cuerpo Fisico", "Socrates Sculpture Park", "2026-09-20", "15:00"),
]
check("non-subset (bilingual) titles NOT merged by dedupe_subset", len(dedupe_subset(mexfest)) == 2)

# --- dedupe_subset: generic 'Worship Service' placeholder folds onto a themed
# Sunday's own specific card (Astoria Community Church's calendar keeps both; the
# titles share no subset relation, found via dupe-scan 2026-11-30).
worship = [
    ev("Worship Service", "Astoria Community Church", "2026-12-13", "10:30"),
    ev("Lessons and Carols Service", "Astoria Community Church", "2026-12-13", "10:30"),
]
out = dedupe_subset(worship)
check("generic Worship Service placeholder collapses onto the themed Sunday's card", len(out) == 1)
check("placeholder collapse keeps the SPECIFIC title", out[0]["title"] == "Lessons and Carols Service")
check("placeholder collapse is order-independent",
      dedupe_subset(list(reversed(worship)))[0]["title"] == "Lessons and Carols Service")
# SAFETY: two genuinely different (non-placeholder) events at the same church slot,
# sharing no subset relation, stay distinct — the new branch only fires when EXACTLY
# one side's normalized title is the literal 'Worship Service' placeholder.
church_distinct = [
    ev("Bible Club", "Astoria Community Church", "2026-12-13", "10:30"),
    ev("Men's Ministry Breakfast", "Astoria Community Church", "2026-12-13", "10:30"),
]
check("two distinct non-placeholder church events NOT merged", len(dedupe_subset(church_distinct)) == 2)
# SAFETY: only the EXACT phrase 'worship service' counts as the placeholder — a real
# event whose own title merely contains those words is never mistaken for it.
church_named = [
    ev("Youth Worship Service Kickoff", "Astoria Community Church", "2026-12-20", "10:30"),
    ev("Potluck Lunch", "Astoria Community Church", "2026-12-20", "10:30"),
]
check("a title merely containing 'worship service' is not the exact placeholder match",
      len(dedupe_subset(church_named)) == 2)

# --- dedupe_subset tokens come from the VENUE-SUFFIX-STRIPPED title ---------------
# A curator roundup titles the event after the PLACE ("Outdoor Cinema at Socrates
# Sculpture Park", no time) while the venue's own listing names the film ("Outdoor
# Cinema: Bouchra"). Un-stripped, the curator copy contributes {outdoor, cinema,
# socrates} and the subset relation to {outdoor, cinema, bouchra} is lost, so the
# screening shipped twice on every Socrates cinema night.
cinema = [
    ev("Outdoor Cinema: Bouchra", "Socrates Sculpture Park", "2026-09-12", "18:00"),
    ev("Outdoor Cinema at Socrates Sculpture Park", "Socrates Sculpture Park", "2026-09-12", None),
]
out = dedupe_subset(cinema)
check("venue-named curator title folds onto the venue's fuller title", len(out) == 1)
check("venue-suffix fold keeps the film's own title", out[0]["title"] == "Outdoor Cinema: Bouchra")
# SAFETY: the SAME venue-named copy must not swallow a genuinely different event at
# that venue the same day (Socrates really runs both on 2026-09-12).
cinema_other = [
    ev("Cinema Kids: Native Stories", "Socrates Sculpture Park", "2026-09-12", "11:00"),
    ev("Outdoor Cinema at Socrates Sculpture Park", "Socrates Sculpture Park", "2026-09-12", None),
]
check("venue-suffix fold does NOT merge a different event at the same venue",
      len(dedupe_subset(cinema_other)) == 2)
# SAFETY: the fold strips the venue tail ONLY, never a '| tagline' — two different
# screenings of one series at the same venue+time must stay distinct.
tagline = [
    ev("Movie Night | Horror Edition", "Socrates Sculpture Park", "2026-09-12", "18:00"),
    ev("Movie Night | Comedy Edition", "Socrates Sculpture Park", "2026-09-12", "18:00"),
]
check("subtitles are NOT stripped by dedupe_subset", len(dedupe_subset(tagline)) == 2)

# --- dedupe_subset provenance tie-break: source order beats title length ----------
# 2026-12-15: CODE Astoria's own NYE page (earlier source) lost to events.qns.com's
# copy because the aggregator's title was the fuller token set.
def ranked(title, community, rank, url):
    e = ev(title, community, "2026-12-31", "21:00")
    e["_src_rank"], e["source_url"] = rank, url
    return e
venue_nye = ranked("NYE 2027 at CODE Astoria ft. Spinking & Pereira", "CODE Astoria", 226,
                   "https://www.codeastorianyc.com/event-details/new-years-eve-code")
qns_nye = ranked("Code Astoria New Year's Eve Party 2027", "Code Astoria", 267,
                 "https://events.qns.com/event/code-astoria-new-years-eve-party-2027/")
for order in ([venue_nye, qns_nye], [qns_nye, venue_nye]):
    rep = []
    out = dedupe_subset([dict(x) for x in order], rep)
    check("provenance: same-slot subset copies collapse to 1", len(out) == 1)
    check("provenance: the EARLIER source wins whichever title is fuller",
          out[0]["source_url"].startswith("https://www.codeastorianyc.com"))
    check("provenance: the merge is logged as a source-order call",
          "earlier" in rep[0]["method"])
# an aggregator copy with the LONGER title still loses to the venue's own, earlier one
short_venue = [ranked("Summer Spin", "Museum of the Moving Image", 10, "https://movingimage.org/x"),
               ranked("Summer Spin Series", "Museum of the Moving Image", 200, "https://events.qns.com/x")]
check("provenance: earlier venue source kept over a fuller aggregator title",
      dedupe_subset(short_venue)[0]["source_url"] == "https://movingimage.org/x")
# SAME source (equal rank) or no rank at all: unchanged, the fuller title wins
same_src = [ranked("WEDNESDAY Evening Run", "Astoria Runners", 5, "https://meetup.com/a"),
            ranked("Special WEDNESDAY Evening Holiday Run", "Astoria Runners", 5, "https://meetup.com/a")]
check("provenance: same-source copies still keep the fuller title",
      dedupe_subset(same_src)[0]["title"] == "Special WEDNESDAY Evening Holiday Run")
mixed = [dict(short_venue[0]), dict(short_venue[1])]
del mixed[0]["_src_rank"]
check("provenance: a missing rank falls back to the fuller title",
      dedupe_subset(mixed)[0]["title"] == "Summer Spin Series")

# --- dedupe_fuzzy: numeral/descriptor variance of the same event collapses --------
# 'Part 2 Screening' vs 'Part II | 45th Anniversary' at SingleCut the same night.
friday_fuzzy = [
    ev("Friday the 13th Part 2 Screening", "SingleCut Beersmiths", "2026-07-22", "19:30"),
    ev("Friday the 13th Part II | 45th Anniversary", "SingleCut Beersmiths QNS", "2026-07-22", "19:30"),
]
out = dedupe_fuzzy(friday_fuzzy)
check("fuzzy collapses numeral/descriptor variants of the same event", len(out) == 1)
# SAFETY: two genuinely different simultaneous events sharing only weak tokens stay
kids = [
    ev("Kids Art Class", "Variety Boys & Girls Club", "2026-07-25", "15:00"),
    ev("Kids Music Class", "Variety Boys & Girls Club", "2026-07-25", "15:00"),
]
check("fuzzy does NOT merge different simultaneous events (only 2 weak shared tokens)",
      len(dedupe_fuzzy(kids)) == 2)
# SAFETY: strong overlap but DIFFERENT venues → kept separate
friday_cross = [
    ev("Friday the 13th Part 2 Screening", "SingleCut Beersmiths", "2026-07-22", "19:30"),
    ev("Friday the 13th Part II Screening", "Zero Vision Cinema", "2026-07-22", "19:30"),
]
check("fuzzy does NOT merge strong overlap across different venues", len(dedupe_fuzzy(friday_cross)) == 2)
# SAFETY: bilingual pair (3 shared but <60% of the larger title) → kept separate
mex_fuzzy = [
    ev("MexFest Presents Cuerpxs en Resonancia Physical Body Release Repair Trace", "Socrates Sculpture Park", "2026-09-20", "15:00"),
    ev("MexFest presenta Cuerpxs en Resonancia Cuerpo Fisico Liberacion Reparacion Rastro", "Socrates Sculpture Park", "2026-09-20", "15:00"),
]
check("fuzzy does NOT merge bilingual pair (overlap below containment floor)",
      len(dedupe_fuzzy(mex_fuzzy)) == 2)

# --- dedupe_primary: a group's event listed by BOTH the group and its venue -------
# subtitle-stripped primary titles identical (>=3 tokens), same date, ANY venue.
feminist = [
    ev("Astoria Feminist Book Group — Women Without Men", "Astoria Feminist Book Group", "2026-07-25", "18:00"),
    ev("Astoria Feminist Book Group", "Q.E.D. Astoria", "2026-07-25", "19:00"),
]
out = dedupe_primary(feminist)
check("group-vs-venue subtitle dup collapses cross-venue", len(out) == 1)
check("dedupe_primary keeps the fuller (subtitled) title",
      out[0]["title"] == "Astoria Feminist Book Group — Women Without Men")
# SAFETY: generic primary title (<3 distinctive tokens) never merges
generic = [
    ev("Trivia — Round 1", "The Bonnie", "2026-07-25", "20:00"),
    ev("Trivia — Round 2", "Lily's Astoria", "2026-07-25", "20:00"),
]
check("generic sub-3-token primary titles NOT merged", len(dedupe_primary(generic)) == 2)
# SAFETY: same 3+ tokens but DIFFERENT primary (not just a subtitle) → not merged
distinct = [
    ev("Comics Critique Crew", "The Collaboratory", "2026-07-25", "18:30"),
    ev("Comics Crew Fundraiser Night", "Q.E.D. Astoria", "2026-07-25", "18:30"),
]
check("different multi-word primaries NOT merged", len(dedupe_primary(distinct)) == 2)
# SAFETY (2026-10-22): "night" is a stopword, so these key identically. Two bars, two
# start times: two parties. Cross-venue equality needs both times within an hour.
bars = [
    ev("Halloween Costume Party", "The Bonnie", "2026-10-31", "21:00"),
    ev("Halloween Costume Party Night", "Sweet Afton", "2026-10-31", "18:00"),
]
check("same tokens at two bars at different times NOT merged", len(dedupe_primary(bars)) == 2)
# SAFETY: a missing time is not evidence across venues (stricter than times_close)
bars_untimed = [
    ev("Halloween Costume Party", "The Bonnie", "2026-10-31", "21:00"),
    ev("Halloween Costume Party Night", "Sweet Afton", "2026-10-31", None),
]
check("same tokens at two bars with one time missing NOT merged",
      len(dedupe_primary(bars_untimed)) == 2)
# ...but the same venue still folds an untimed copy (no time check there)
check("same tokens at the SAME venue with one time missing still merge",
      len(dedupe_primary([
          ev("Halloween Costume Party", "The Bonnie", "2026-10-31", "21:00"),
          ev("Halloween Costume Party Night", "The Bonnie (@thebonnie)", "2026-10-31", None),
      ])) == 1)
# A time-mismatched first copy must not block a later, time-matching one.
check("a far-off same-title copy doesn't shadow a matching one",
      len(dedupe_primary([
          ev("Astoria Feminist Book Group", "Q.E.D. Astoria", "2026-07-25", "10:00"),
          ev("Astoria Feminist Book Group", "Astoria Bookshop", "2026-07-25", "19:00"),
          ev("Astoria Feminist Book Group — Women Without Men", "Astoria Feminist Book Group",
             "2026-07-25", "18:30"),
      ])) == 2)
# SAFETY: a time-like colon in the title is not treated as a subtitle separator
check("colon without a following space is not a subtitle split",
      len(dedupe_primary([
          ev("Doors 7:30 Show", "Venue A", "2026-07-25", "19:30"),
          ev("Doors 7:30", "Venue B", "2026-07-25", "19:30")])) == 2)

# --- dedupe_primary subset branch: cross-venue subset title, same exact minute -------
# 2026-10-22: QPL Broadway lists the festival session under its full name; the festival's
# own Eventbrite abbreviates it 'QW' and lists itself as the venue. Same 11:00 slot.
qw = [
    ev("Queens World First Amendment Film and Arts Festival: Queens Memory Listening Tour",
       "Queens Public Library — Broadway (Astoria)", "2026-11-13", "11:00"),
    ev("QW First Amendment Film and Arts Festival: Queens Memory Listening Tour",
       "Queens World Film Festival", "2026-11-13", "11:00"),
]
out = dedupe_primary(qw)
check("cross-venue subset title at the same minute collapses (host vs organizer)", len(out) == 1)
check("subset branch keeps the fuller title", out[0]["community"].startswith("Queens Public Library"))
# 2026-10-27: one account posted the crawl twice, once at its first stop, once with the route.
strut = [
    ev("Walking Queens Third Annual Spooky Strut", "Hashtag Cafe", "2026-10-27", "19:00"),
    ev("3rd Annual Walking Queens Spooky Strut",
       "Hashtag Cafe, Maggie Hall's, Astoria Tavern, The Wolfhound", "2026-10-27", "19:00"),
]
check("ordinal-variant subset title collapses across venue labels", len(dedupe_primary(strut)) == 1)
# SAFETY: a 3-token generic subset at two bars at the same minute is two parties
parties = [
    ev("Halloween Costume Party", "The Bonnie", "2026-10-31", "21:00"),
    ev("Halloween Costume Party Contest", "Sweet Afton", "2026-10-31", "21:00"),
]
check("3-token cross-venue subset NOT merged (floor is 4)", len(dedupe_primary(parties)) == 2)
# SAFETY: a >=4-token subset at a DIFFERENT minute stays apart (no time tolerance here)
strut_late = [
    ev("Walking Queens Third Annual Spooky Strut", "Hashtag Cafe", "2026-10-27", "19:00"),
    ev("3rd Annual Walking Queens Spooky Strut", "The Wolfhound", "2026-10-27", "21:00"),
]
check("cross-venue subset at a different minute NOT merged", len(dedupe_primary(strut_late)) == 2)
# SAFETY: a missing time never satisfies the exact-minute guard
strut_untimed = [
    ev("Walking Queens Third Annual Spooky Strut", "Hashtag Cafe", "2026-10-27", "19:00"),
    ev("3rd Annual Walking Queens Spooky Strut", "The Wolfhound", "2026-10-27", None),
]
check("cross-venue subset with one time missing NOT merged", len(dedupe_primary(strut_untimed)) == 2)
# SAFETY: strong overlap that is not a subset (each has a word the other lacks) stays apart
sessions = [
    ev("Queens Memory Listening Tour Morning Session", "Queens Public Library — Broadway (Astoria)",
       "2026-11-13", "11:00"),
    ev("Queens Memory Listening Tour Oral History Workshop", "Queens Public Library — Steinway (Astoria)",
       "2026-11-13", "11:00"),
]
check("same-minute overlap without a subset relation NOT merged", len(dedupe_primary(sessions)) == 2)

# --- 'Fest' folds onto 'festival' for token comparison (2026-10-22) -----------------
# 31st Ave Open Street's own site lists 'Little Egypt Fest'; the same account's IG post
# reads 'Little Egypt Festival' with location 'Astoria, Queens'. Same date and 13:00.
egypt = [
    ev("Little Egypt Fest", "31st Ave Open Street", "2026-11-14", "13:00"),
    ev("Little Egypt Festival", "Astoria, Queens", "2026-11-14", "13:00"),
]
out = dedupe_primary(egypt)
check("'Fest' vs 'Festival' spelling of one event collapses", len(out) == 1)
check("fest fold keeps the first (official site) copy", out[0]["community"] == "31st Ave Open Street")
check("fest fold is keying-only (display title untouched)", out[0]["title"] == "Little Egypt Fest")
check("significant_tokens folds bare 'fest' only",
      significant_tokens("Taco Fest") == {"taco", "festival"}
      and "mexfest" in significant_tokens("MexFest 2026"))
# SAFETY: two different festivals the same day share only the generic 'festival' token
fests = [
    ev("Leaf Fest Day One", "Astoria Park Alliance", "2026-11-14", "10:00"),
    ev("Little Egypt Festival", "31st Ave Open Street", "2026-11-14", "10:00"),
]
check("different festivals sharing only 'festival' NOT merged",
      len(dedupe_primary(fests)) == 2 and len(dedupe_fuzzy(fests)) == 2
      and len(dedupe_subset(fests)) == 2)

# --- host venue lists a visiting series by the SERIES' NAME -------------------------
# 2026-10-12: The Ditty's monthly-events page lists 'Astoria Horror Club' at 19:00 while
# the club's own site lists that night's film, 'The Descent (2005)', at The Ditty, 19:00.
# No title token is shared, so only the title==community bridge sees it.
def evl(title, community, date, time, location=None):
    e = ev(title, community, date, time)
    e["location"] = location
    return e

_pres = dedupe_presenter_listing([
    evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
    evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00",
        "The Ditty, 35-03 Ditmars Blvd, Astoria, NY 11105"),
])
check("host's series-name listing folds onto the presenter's own film listing",
      len(_pres) == 1 and _pres[0]["title"] == "The Descent (2005)")
# SAFETY: a different start minute is a different night/slot -> keep both
check("presenter fold needs the exact same minute",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "21:00", "The Ditty")])) == 2)
# SAFETY: the presenter's event must be AT the host venue (same series elsewhere that night)
check("presenter fold needs the presenter located at the host",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "Q.E.D. Astoria"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: a one-word generic title ('Trivia') never bridges to a community named 'Trivia'
check("presenter fold ignores one-word titles",
      len(dedupe_presenter_listing([
          evl("Quiz Night Finals", "Trivia", "2026-10-12", "19:00", "The Ditty"),
          evl("Trivia", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: an unrelated title at the host never folds (title must EQUAL the community)
check("presenter fold needs title == presenter's community",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club Halloween Party", "The Ditty", "2026-10-12", "19:00",
              "The Ditty")])) == 2)

print("\nall dedupe tests passed")


# --- dedupe_same_source: two IG-extraction variants of ONE post -------------------
POST = "https://www.instagram.com/p/DbIyxgunCQ-/"
variants = [
    ev("Astoria Trash Club Clean-Up + Movie at Stuart Cinema & Cafe", "Stuart Cinema & Cafe",
       "2026-07-26", "11:00", source_url=POST),
    ev("Cleanup + The Odyssey screening at Stuart Cinema", "Stuart Cinema & Cafe",
       "2026-07-26", "11:00", source_url=POST),
]
merged = dedupe_same_source(variants)
check("same IG post + venue + date + time merges to one", len(merged) == 1)
check("dedupe_same_source keeps the fuller title",
      merged[0]["title"].startswith("Astoria Trash Club"))

# SAFETY: a shared calendar url (not a social permalink) must NOT merge two same-time
# events — MoMI's ical reuses one url for every film, so parallel screenings must stay.
ICAL = "https://www.movingimage.us/calendar"
parallel = [
    ev("Obsession", "Museum of the Moving Image", "2026-07-25", "15:00", source_url=ICAL),
    ev("Mad Max: Fury Road", "Museum of the Moving Image", "2026-07-25", "15:00", source_url=ICAL),
]
check("shared non-permalink url does NOT merge parallel same-time events",
      len(dedupe_same_source(parallel)) == 2)

# SAFETY: one roundup IG post listing events at DIFFERENT venues/times stays split.
ROUNDUP = "https://www.instagram.com/p/ROUNDUP123/"
roundup = [
    ev("Paint n Sip at SingleCut", "SingleCut Beersmiths", "2026-07-25", "19:00", source_url=ROUNDUP),
    ev("Trivia at Bohemian Hall", "Bohemian Hall Beer Garden", "2026-07-25", "20:00", source_url=ROUNDUP),
]
check("one roundup post across different venues/times stays split",
      len(dedupe_same_source(roundup)) == 2)

# Same permalink + venue + date but NO posted time on either side ('Halloweekend
# Brunch' / 'Halloweekend Brunch (Sunday)') still needs to merge — the title-overlap
# safety rail stands in for the missing time.
BRUNCH = "https://www.instagram.com/p/DfFpOPyIZ_v/"
brunch = [
    ev("Halloweekend Brunch (Sunday)", "The Bonnie", "2026-11-01", None, source_url=BRUNCH),
    ev("Halloweekend Brunch", "The Bonnie", "2026-11-01", None, source_url=BRUNCH),
]
check("same permalink + venue + date, both missing time, merges",
      len(dedupe_same_source(brunch)) == 1)

# SAFETY: same permalink + venue + date, BOTH missing time, but unrelated titles
# (no shared significant token) — a roundup naming two different untimed happenings
# at one venue on one day must stay split.
untimed_roundup = [
    ev("Trivia Night", "The Bonnie", "2026-11-01", None, source_url=BRUNCH),
    ev("Live Music Showcase", "The Bonnie", "2026-11-01", None, source_url=BRUNCH),
]
check("same permalink + venue + date, both missing time, no title overlap stays split",
      len(dedupe_same_source(untimed_roundup)) == 2)


# --- dedupe_same_account: ONE account, ONE happening, TWO different posts ----------
def iga(title, community, date, time, ig, source_url=None):
    e = ev(title, community, date, time, source_url=source_url)
    e["_ig_source"] = ig
    return e

# @astoriatrashclub announced one Olia cleanup in two separate posts (distinct
# permalinks, so dedupe_same_source misses); titles share only {trash} after
# 'astoria'/'club' drop as stopwords, far below the fuzzy floor.
trash = [
    iga("Astoria Trash Club — Pick Up Trash, Pick Up Friends!", "Olia (Astoria)",
        "2026-08-23", "15:00", "astoriatrashclub", "https://www.instagram.com/p/DcM7QQonDCd/"),
    iga("Astoria Trash Club Cleanup: Olia", "Olia",
        "2026-08-23", "15:00", "astoriatrashclub", "https://www.instagram.com/p/Dbdpbf3OIEv/"),
]
merged = dedupe_same_account(trash, [])
check("same IG account + venue + date + exact time merges to one", len(merged) == 1)
check("dedupe_same_account keeps the fuller title",
      merged[0]["title"].startswith("Astoria Trash Club — Pick"))

# SAFETY: same account + venue + date but DIFFERENT times = two real shows, stay split.
two_shows = [
    iga("Early Set", "The Local", "2026-08-23", "19:00", "somevenue"),
    iga("Late Set", "The Local", "2026-08-23", "21:30", "somevenue"),
]
check("same account, different times stay split (exact-minute guard)",
      len(dedupe_same_account(two_shows)) == 2)

# SAFETY: same account + date + time but DIFFERENT venues (a roundup) stay split.
across_venues = [
    iga("Yoga", "Rainey Park", "2026-08-23", "10:00", "curatoracct"),
    iga("Zine Club", "31st Ave Open Street", "2026-08-23", "10:00", "curatoracct"),
]
check("same account, different venues stay split",
      len(dedupe_same_account(across_venues)) == 2)

# SAFETY: events with NO _ig_source (a museum's own ical) are untouched — two same-time
# screenings at one venue must survive (this pass only ever keys on the IG handle).
no_handle = [
    ev("Obsession", "Museum of the Moving Image", "2026-08-23", "15:00"),
    ev("Mad Max: Fury Road", "Museum of the Moving Image", "2026-08-23", "15:00"),
]
check("no _ig_source: same-venue same-time events are left alone",
      len(dedupe_same_account(no_handle)) == 2)

# --- dedupe_curators: TWO different curator roundups, ONE happening ----------------
CURATORS = ["weheartastoria", "astorialive"]

# We Heart Astoria and Astoria Live each ran a Sunday round-up that both listed the
# same Socrates yoga class; titles share only {yoga}, but the org name "Astoria Yoga"
# bridges them run-together, and they collide on venue + date + exact minute.
yoga = [
    iga("Free yoga class with @astoria.yoga", "Socrates Sculpture Park",
        "2026-08-23", "10:00", "weheartastoria", "https://www.instagram.com/p/DcUPp15ktWV/"),
    iga("Yoga at Socrates with Astoria Yoga", "Socrates Sculpture Park",
        "2026-08-23", "10:00", "astorialive", "https://www.instagram.com/p/DcJwXNenNae/"),
]
ymerged = dedupe_curators(yoga, CURATORS)
check("two curator roundups of one event merge to 1 (run-together org-name bridge)",
      len(ymerged) == 1)

# name-bridge via >=2 shared significant tokens (no run-together needed); the two
# titles differ in length so the "keep the fuller title" tie-break is exercised.
women = [
    iga("Women of Astoria story-sharing event", "Chateau le Woof",
        "2026-08-23", "15:00", "weheartastoria"),
    iga("She Was Here x Women of Astoria", "Chateau le Woof",
        "2026-08-23", "15:00", "astorialive"),
]
wmerged = dedupe_curators(women, CURATORS)
check("two curator roundups sharing a distinctive name merge", len(wmerged) == 1)
check("dedupe_curators keeps the fuller title",
      wmerged[0]["title"] == "Women of Astoria story-sharing event")

# SAFETY: two GENUINELY DIFFERENT events at one venue+minute (no name bridge) stay split
diff_events = [
    iga("Kids Art Class", "31st Ave Open Street", "2026-08-23", "13:00", "weheartastoria"),
    iga("Adult Poetry Reading", "31st Ave Open Street", "2026-08-23", "13:00", "astorialive"),
]
check("different events at same venue+minute (no name bridge) NOT merged",
      len(dedupe_curators(diff_events, CURATORS)) == 2)

# SAFETY: same happening but DIFFERENT minute = leave split (exact-minute guard)
diff_time = [
    iga("Yoga at Socrates with Astoria Yoga", "Socrates Sculpture Park",
        "2026-08-23", "10:00", "weheartastoria"),
    iga("Astoria Yoga class", "Socrates Sculpture Park",
        "2026-08-23", "18:00", "astorialive"),
]
check("same name at different minutes stays split", len(dedupe_curators(diff_time, CURATORS)) == 2)

# SAFETY: SAME curator account (two of its own posts) is NOT this pass's job —
# dedupe_same_account owns that; dedupe_curators leaves them for it.
same_acct = [
    iga("Astoria Yoga class", "Socrates Sculpture Park", "2026-08-23", "10:00", "weheartastoria"),
    iga("Yoga with Astoria Yoga", "Socrates Sculpture Park", "2026-08-23", "10:00", "weheartastoria"),
]
check("same curator account left for dedupe_same_account", len(dedupe_curators(same_acct, CURATORS)) == 2)

# SAFETY: a PRIMARY (non-curator) copy is never dropped here — only curator×curator
prim_pair = [
    iga("Yoga at Socrates with Astoria Yoga", "Socrates Sculpture Park",
        "2026-08-23", "10:00", "weheartastoria"),
    iga("Astoria Yoga morning flow", "Socrates Sculpture Park",
        "2026-08-23", "10:00", "astoriayoga"),   # the venue/org's own account
]
check("a primary account copy is not touched by dedupe_curators",
      len(dedupe_curators(prim_pair, CURATORS)) == 2)

# SAFETY: empty curator list = no-op
check("dedupe_curators empty curator list is a no-op", len(dedupe_curators(yoga, [])) == 2)

# SAFETY: different venues (a roundup lists many) stay split
diff_venue = [
    iga("Astoria Yoga class", "Socrates Sculpture Park", "2026-08-23", "10:00", "weheartastoria"),
    iga("Astoria Yoga class", "Rainey Park", "2026-08-23", "10:00", "astorialive"),
]
check("curator copies at different venues stay split", len(dedupe_curators(diff_venue, CURATORS)) == 2)

# --- host venue lists a visiting series by the SERIES' NAME -------------------------
# 2026-10-12: The Ditty's monthly-events page lists 'Astoria Horror Club' at 19:00 while
# the club's own site lists that night's film, 'The Descent (2005)', at The Ditty, 19:00.
# No title token is shared, so only the title==community bridge sees it.
def evl(title, community, date, time, location=None):
    e = ev(title, community, date, time)
    e["location"] = location
    return e

_pres = dedupe_presenter_listing([
    evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
    evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00",
        "The Ditty, 35-03 Ditmars Blvd, Astoria, NY 11105"),
])
check("host's series-name listing folds onto the presenter's own film listing",
      len(_pres) == 1 and _pres[0]["title"] == "The Descent (2005)")
# SAFETY: a different start minute is a different night/slot -> keep both
check("presenter fold needs the exact same minute",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "21:00", "The Ditty")])) == 2)
# SAFETY: the presenter's event must be AT the host venue (same series elsewhere that night)
check("presenter fold needs the presenter located at the host",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "Q.E.D. Astoria"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: a one-word generic title ('Trivia') never bridges to a community named 'Trivia'
check("presenter fold ignores one-word titles",
      len(dedupe_presenter_listing([
          evl("Quiz Night Finals", "Trivia", "2026-10-12", "19:00", "The Ditty"),
          evl("Trivia", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: an unrelated title at the host never folds (title must EQUAL the community)
check("presenter fold needs title == presenter's community",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club Halloween Party", "The Ditty", "2026-10-12", "19:00",
              "The Ditty")])) == 2)

print("\nall dedupe tests passed")


# --- digit-space normalization: "Grove 34" == "Grove34" across sources -----------
grove = [
    ev("Grove34 5year Anniversary", "Grove34", "2026-07-25", "19:30"),
    ev("Grove 34 5 Year Anniversary", "Grove 34", "2026-07-25", "19:30"),
]
check("digit-spacing venue+title variants collapse to one", len(dedupe(grove)) == 1)
improv = [
    ev("Monday Improv Jam", "Grove34", "2026-07-27", "21:00"),
    ev("Improv Jam", "Grove 34", "2026-07-27", "21:00"),
]
out = dedupe_subset(improv)
check("subset merge works across digit-spacing venue variants", len(out) == 1)
check("subset keeps the fuller (official) title", out[0]["title"] == "Monday Improv Jam")
# SAFETY: same club, same night, two different shows 2h apart stay separate
twoshows = [
    ev("Doug and Friends", "Grove34", "2026-07-31", "20:00"),
    ev("Doug & Friends | A Late Night Comedy Show", "Grove 34", "2026-07-31", "22:00"),
]
check("distant-time same-night shows NOT merged", len(dedupe_subset(twoshows)) == 2)

# --- host venue lists a visiting series by the SERIES' NAME -------------------------
# 2026-10-12: The Ditty's monthly-events page lists 'Astoria Horror Club' at 19:00 while
# the club's own site lists that night's film, 'The Descent (2005)', at The Ditty, 19:00.
# No title token is shared, so only the title==community bridge sees it.
def evl(title, community, date, time, location=None):
    e = ev(title, community, date, time)
    e["location"] = location
    return e

_pres = dedupe_presenter_listing([
    evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
    evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00",
        "The Ditty, 35-03 Ditmars Blvd, Astoria, NY 11105"),
])
check("host's series-name listing folds onto the presenter's own film listing",
      len(_pres) == 1 and _pres[0]["title"] == "The Descent (2005)")
# SAFETY: a different start minute is a different night/slot -> keep both
check("presenter fold needs the exact same minute",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "21:00", "The Ditty")])) == 2)
# SAFETY: the presenter's event must be AT the host venue (same series elsewhere that night)
check("presenter fold needs the presenter located at the host",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "Q.E.D. Astoria"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: a one-word generic title ('Trivia') never bridges to a community named 'Trivia'
check("presenter fold ignores one-word titles",
      len(dedupe_presenter_listing([
          evl("Quiz Night Finals", "Trivia", "2026-10-12", "19:00", "The Ditty"),
          evl("Trivia", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: an unrelated title at the host never folds (title must EQUAL the community)
check("presenter fold needs title == presenter's community",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club Halloween Party", "The Ditty", "2026-10-12", "19:00",
              "The Ditty")])) == 2)

print("\nall dedupe tests passed")


# --- numbered-street ordinals: "31 Ave" == "31st Ave" ---------------------------
# Astoria is numbered streets; two sources spelling one venue both ways used to key
# as different venues, silently splitting every venue-scoped pass.
zine = [
    ev("Astoria Zine Club x Journal Club Meetup", "31 Ave Open Street", "2026-07-25", "13:00"),
    ev("Astoria Zine Club x Astoria Journal Club", "31st Ave Open Street", "2026-07-25", "13:00"),
]
out = dedupe_subset(zine)
check("ordinal street-name variants collapse to one", len(out) == 1)
check("ordinal collapse keeps the fuller title",
      out[0]["title"] == "Astoria Zine Club x Journal Club Meetup")
check("30th Ave == 30 Ave for keying",
      dedupe([ev("Trivia", "30th Ave Bar", "2026-08-01", "20:00"),
               ev("Trivia", "30 Ave Bar", "2026-08-01", "20:00")]) .__len__() == 1)
# SAFETY: different numbered streets must NOT merge
check("different street numbers stay separate",
      len(dedupe([ev("Yoga", "31st Ave Open Street", "2026-08-01", "10:00"),
                  ev("Yoga", "34th Ave Open Street", "2026-08-01", "10:00")])) == 2)


# --- mixed alphanumerics bridge spelling variants ("Grove34" vs "Grove 34") -----
# The official site writes "Grove34 5year Anniversary"; the IG aggregator writes
# "Grove 34 5 Year Anniversary Show". Before the alpha-run augmentation these shared
# only {anniversary} and shipped as a visible duplicate.
grove = [
    ev("Grove34 5year Anniversary", "Grove34", "2026-07-25", "19:30"),
    ev("Grove 34 5 Year Anniversary Show", "Grove 34", "2026-07-25", "19:30"),
]
out = dedupe_fuzzy(grove)
check("alphanumeric spelling variants collapse to one", len(out) == 1)
check("keeps the official source's title (more significant tokens)",
      out[0]["title"] == "Grove34 5year Anniversary")
check("alpha-run augmentation is additive, not a split",
      {"13th", "45th"} <= (significant_tokens("Friday the 13th") | significant_tokens("45th Anniversary")))
# SAFETY: augmentation must not fuse two genuinely different numbered things
check("different numbered editions stay separate",
      len(dedupe_fuzzy([ev("Trivia Round 1", "Bar X", "2026-08-01", "20:00"),
                        ev("Bingo Round 2", "Bar X", "2026-08-01", "20:00")])) == 2)


# --- curator re-post loses to the group's own post ------------------------------
CUR = ["weheartastoria", "astorialive"]


def igev(title, community, time, src, date="2026-07-25"):
    e = ev(title, community, date, time)
    e["_ig_source"] = src
    return e


zine = [
    igev("Astoria Zine Club x Journal Club Meetup", "31 Ave Open Street", "13:00", "weheartastoria"),
    igev("Zine-making meetup at 31st Ave Open Street", "31st Ave Open Street", "13:00", "astoriazineclub"),
]
out = prefer_primary_over_curator(zine, CUR)
check("curator re-post dropped in favour of the group's own", len(out) == 1)
check("the PRIMARY copy survives (provenance beats a longer title)",
      out[0]["_ig_source"] == "astoriazineclub")

# SAFETY: two genuinely different events at one busy venue+minute must survive
check("different events at the same venue+minute are NOT merged",
      len(prefer_primary_over_curator([
          igev("Sunset Power Yoga", "31st Ave Open Street", "13:00", "weheartastoria"),
          igev("Zine-making meetup", "31st Ave Open Street", "13:00", "astoriazineclub"),
      ], CUR)) == 2)
# SAFETY: different times = different events, even with matching words
check("same title at different times is NOT merged",
      len(prefer_primary_over_curator([
          igev("Zine Club Meetup", "31st Ave Open Street", "13:00", "weheartastoria"),
          igev("Zine Club Meetup", "31st Ave Open Street", "18:00", "astoriazineclub"),
      ], CUR)) == 2)
# SAFETY: two curators covering one event — not this pass's job, leave both
check("two curator copies are left for the other passes",
      len(prefer_primary_over_curator([
          igev("Zine Club Meetup", "31st Ave Open Street", "13:00", "weheartastoria"),
          igev("Zine Club Meetup", "31st Ave Open Street", "13:00", "astorialive"),
      ], CUR)) == 2)
# SAFETY: no curators configured = no-op
check("empty curator list is a no-op", len(prefer_primary_over_curator(zine, [])) == 2)
# SAFETY: a curator's UNIQUE event (no primary covering it) is kept
check("curator-only event is kept",
      len(prefer_primary_over_curator([
          igev("Rooftop Movie Night", "Some Bar", "20:00", "astorialive")], CUR)) == 1)

# --- curator re-post with a RUN-TOGETHER name (the concatenation failure mode) -----
# A curator paraphrases the group's own post AND spells the name run-together, so it
# shares ZERO significant tokens with the spaced primary title ("astoriazineclub" vs
# "Astoria Zine Club", "CatVideoFest" vs "Cat Video Fest") — the >=2 sig-token bar
# can't see the match. Provenance + same venue + exact minute still identify it as the
# same event; a run-together name bridges the spelling.
zine_concat = [
    igev("astoriazineclub 2-year celebration", "Heart of Gold", "16:00", "weheartastoria"),
    igev("Astoria Zine Club 2nd Birthday", "Heart of Gold", "16:00", "astoriazineclub"),
]
out = prefer_primary_over_curator(zine_concat, CUR)
check("curator run-together name drops against the group's spaced title", len(out) == 1)
check("the group's own (primary) copy survives the concat merge",
      out[0]["_ig_source"] == "astoriazineclub")

# the primary can be a NON-IG source (a museum's own ical, no _ig_source at all):
# curator "Cat Video Fest 2026" vs MoMI's own "CatVideoFest 2026".
catvideo = [
    igev("Cat Video Fest 2026", "Museum of the Moving Image", "13:00", "weheartastoria"),
    ev("CatVideoFest 2026", "Museum of the Moving Image", "2026-07-25", "13:00"),
]
out = prefer_primary_over_curator(catvideo, CUR)
check("curator copy loses to a non-IG primary via run-together match", len(out) == 1)
check("the authoritative non-IG copy survives", out[0].get("_ig_source") is None)

# SAFETY: two different events at same venue+minute sharing only a bare ordinary word
# (single==single, e.g. 'celebration' — no multi-word bridge) must NOT merge.
concat_notdup = [
    igev("Anniversary Celebration Party", "Heart of Gold", "16:00", "weheartastoria"),
    igev("Retirement Celebration Dinner", "Heart of Gold", "16:00", "somegroup"),
]
check("shared bare word (no multi-word bridge) does NOT merge",
      len(prefer_primary_over_curator(concat_notdup, CUR)) == 2)

# --- curator re-post with a HANDLE carrying a trailing "NYC"/"QNS" suffix --------
# A curator tags the host group's handle run-together with a geo suffix the group's
# own spaced name never carries ("@RaisingAstoriaNYC" vs "Raising Astoria"), which used
# to beat even the run-together bridge (the "nyc" tail made the fused forms unequal).
cookie_nyc = [
    igev("Cookie swap with @RaisingAstoriaNYC", "Ebb & Bloom", "11:00", "weheartastoria", date="2026-12-13"),
    ev("Baked Good Sale w/ Raising Astoria", "ebb & bloom cafe", "2026-12-13", "11:00"),
]
out = prefer_primary_over_curator(cookie_nyc, CUR)
check("curator handle with trailing NYC suffix drops against the spaced primary name",
      len(out) == 1)
check("the non-curator primary copy survives", out[0].get("_ig_source") is None)

# SAFETY: stripping the geo suffix must not bridge two genuinely different events
check("unrelated NYC-suffixed handle does not accidentally bridge different events",
      len(prefer_primary_over_curator([
          igev("Trivia Night with @QuizmastersNYC", "Heart of Gold", "20:00", "weheartastoria", date="2026-12-13"),
          igev("Bingo Night", "Heart of Gold", "20:00", "somegroup", date="2026-12-13"),
      ], CUR)) == 2)

# --- venue-type descriptor fold: "Mad Donkey" == "Mad Donkey Beer Bar & Grill" ----
# A venue posts its own IG as bare "Mad Donkey" while an aggregator/second IG names it
# "Mad Donkey Beer Bar & Grill"; the trailing venue-type descriptors used to split the
# key, so every venue-scoped pass missed the dup.
check("venue-descriptor variants key the same",
      venue_key("Mad Donkey Beer Bar & Grill") == venue_key("Mad Donkey") == "mad donkey")
georgie = [
    ev("Georgie and the Banshees Live at Mad Donkey", "Mad Donkey Beer Bar & Grill", "2026-10-02", "22:00"),
    ev("Georgie and the Banshees at Mad Donkey", "Mad Donkey", "2026-10-02", "22:00"),
]
out = dedupe_fuzzy(georgie)
check("descriptor-fold lets fuzzy collapse the same show to one", len(out) == 1)
check("descriptor-fold keeps the fuller title",
      out[0]["title"] == "Georgie and the Banshees Live at Mad Donkey")
# SAFETY: a genuine two-word "X <descriptor>" name is NOT folded to a bare identity word
# (would collide every Astoria venue), so two different such venues stay distinct.
check("two-word descriptor venues keep their descriptor",
      venue_key("Astoria Bar") == "astoria bar" and venue_key("Astoria Kitchen") == "astoria kitchen")
check("different two-word descriptor venues do NOT merge",
      len(dedupe([ev("Trivia", "Astoria Bar", "2026-10-02", "20:00"),
                  ev("Trivia", "Astoria Kitchen", "2026-10-02", "20:00")])) == 2)
# SAFETY: descriptor-fold does not merge two genuinely different events at one venue.
check("descriptor-fold doesn't merge different events at Mad Donkey",
      len(dedupe_fuzzy([ev("Trivia Night", "Mad Donkey Beer Bar & Grill", "2026-10-02", "19:00"),
                        ev("Georgie and the Banshees", "Mad Donkey", "2026-10-02", "22:00")])) == 2)
# SAFETY: "garden"/"hall" are identity words, never stripped (Bohemian Hall Beer Garden).
check("identity words (garden/hall) are not stripped",
      venue_key("Bohemian Hall Beer Garden") == "bohemian hall beer garden")

# --- venue_aliases: curated spelling folds, without loosening _VENUE_DESC generically ---
from scrapers.normalize import set_venue_aliases

check("with no alias table installed, the two spellings still do NOT key the same",
      venue_key("Bohemian Hall & Beer Garden") != venue_key("Bohemian Beer Garden"))
set_venue_aliases({"Bohemian Hall & Beer Garden": "Bohemian Beer Garden",
                   "St. Joseph Roman Catholic Church": "St. Joseph Church"})
check("an aliased name resolves to its canonical venue key",
      venue_key("Bohemian Hall & Beer Garden") == venue_key("Bohemian Beer Garden"))
check("a second, unrelated alias resolves independently",
      venue_key("St. Joseph Roman Catholic Church") == venue_key("St. Joseph Church"))
check("an un-aliased venue name is unaffected by an active alias table",
      venue_key("Astoria Bar") == "astoria bar" and venue_key("Astoria Kitchen") == "astoria kitchen")
bohemian = [ev("Winter Holiday Craft Market", "Bohemian Hall & Beer Garden",
               "2026-10-07", "18:00"),
            ev("Winter Holiday Craft Market", "Bohemian Beer Garden", "2026-10-07", "18:00")]
check("aliasing lets the venue-scoped dedupe() collapse the same event across the two spellings",
      len(dedupe(bohemian)) == 1)
check("aliasing doesn't merge two DIFFERENT events at the aliased venue",
      len(dedupe([ev("Morning Yoga", "Bohemian Hall & Beer Garden", "2026-10-07", "09:00"),
                 ev("Evening Trivia", "Bohemian Beer Garden", "2026-10-07", "19:00")])) == 2)
set_venue_aliases({})  # reset — later tests assume no alias table installed
check("resetting the alias table restores the un-aliased key",
      venue_key("Bohemian Hall & Beer Garden") != venue_key("Bohemian Beer Garden"))

# --- venue_aliases: "Medusa Art Studio & Events" / "Ditmars Blvd Block Party" ---
# (2026-10-14 dupe-check: two IG posts spelling the same venue differently, each
# below the venue-scoped dedupe_fuzzy floor because venue_key didn't fold them.)
set_venue_aliases({"Medusa Art Studios And Events Bar / Cafe": "Medusa Art Studios",
                   "Medusa Art Studio & Events": "Medusa Art Studios",
                   "Ditmars Blvd (between 31st & 37th)": "Destination Ditmars",
                   "Ditmars Blvd Block Party": "Destination Ditmars"})
check("Medusa's bar/cafe spelling and its '& Events' spelling key the same",
      venue_key("Medusa Art Studios And Events Bar / Cafe") == venue_key("Medusa Art Studio & Events"))
check("Ditmars Blvd's block-span spelling and its 'Block Party' spelling key the same",
      venue_key("Ditmars Blvd (between 31st-37th)") == venue_key("Ditmars Blvd Block Party"))
_medusa = [
    ev("It (Chapter 1) - The Secret Feature", "Medusa Art Studios And Events Bar / Cafe",
       "2026-10-25", "18:00"),
    ev("The Secret Feature presents IT: Chapter One", "Medusa Art Studio & Events",
       "2026-10-25", "18:00"),
]
_medusa_out = dedupe_fuzzy(_medusa)
check("aliasing lets dedupe_fuzzy collapse the Medusa screening across both spellings",
      len(_medusa_out) == 1)
check("dedupe_fuzzy keeps the fuller Medusa title",
      _medusa_out[0]["title"] == "The Secret Feature presents IT: Chapter One")
_ditmars = [
    ev("Horror Movie Screening", "Ditmars Blvd (between 31st-37th)", "2026-10-24", "19:00"),
    ev("Horror Movie Screening (Zero Vision Cinema)", "Ditmars Blvd Block Party",
       "2026-10-24", "19:00"),
]
check("aliasing lets dedupe_fuzzy collapse the Ditmars screening across both spellings",
      len(dedupe_fuzzy(_ditmars)) == 1)
set_venue_aliases({})  # reset — later tests assume no alias table installed

# --- venue_aliases: "Medusa Art Studios and Events" (bare, no Bar/Cafe suffix) ---
# (2026-11-07 dupe-check: an ig-events post attributed to this third spelling, one
# alias short of the existing five Medusa variants, so the venue-scoped dedupe_fuzzy
# floor missed a real Friday the 13th screening double-listing. Installs alongside
# the existing "Bar / Cafe" alias, as sources.json's venue_aliases does in production
# — both resolve to the same canonical venue.)
set_venue_aliases({"Medusa Art Studios And Events Bar / Cafe": "Medusa Art Studios",
                   "Medusa Art Studios and Events": "Medusa Art Studios"})
check("the bare 'and Events' spelling now keys with the canonical venue",
      venue_key("Medusa Art Studios and Events") == venue_key("Medusa Art Studios"))
_medusa13 = [
    ev("Friday the 13th Movie Screening (presented by Scream Scene NYC)",
       "Medusa Art Studios And Events Bar / Cafe", "2026-11-13", "19:00"),
    ev("Friday the 13th (1980) Movie Screening",
       "Medusa Art Studios and Events", "2026-11-13", "19:00"),
]
_medusa13_out = dedupe_fuzzy(_medusa13)
check("aliasing lets dedupe_fuzzy collapse the Nov-13 screening across the bare spelling",
      len(_medusa13_out) == 1)
set_venue_aliases({})  # reset — later tests assume no alias table installed

# --- dupe_supersedes (manual "supersede with fallback") ---
from scrapers.normalize import apply_dupe_supersedes


def evu(title, community, date, source_url, time=None):
    return {"title": title, "community": community, "date": date,
            "time": time, "source_url": source_url}

# keeper present -> deferred copy dropped
_ss_events = [
    evu("Astoria Farmers Market", "Astoria Farmers Market", "2026-08-09", "https://afm.com/"),
    evu("Astoria Farmer's Market", "31st Ave Open Street", "2026-08-09", "https://instagram.com/p/AGG/"),
]
_ss_rule = [{"keep": {"community": "Astoria Farmers Market"},
             "defer": {"community": "31st Ave Open Street", "title_contains": "Farmer"},
             "reason": "aggregator copy of the market's own listing"}]
_ss = apply_dupe_supersedes(_ss_events, _ss_rule)
check("supersede drops the deferred copy", len(_ss) == 1)
check("supersede keeps the authoritative one",
      _ss[0]["community"] == "Astoria Farmers Market")

# FALLBACK: keeper absent -> deferred copy retained (coverage preserved)
_ss_fallback = apply_dupe_supersedes([_ss_events[1]], _ss_rule)
check("supersede fallback: deferred copy survives when keeper is gone",
      len(_ss_fallback) == 1 and _ss_fallback[0]["community"] == "31st Ave Open Street")

# STANDING rule (no date) catches the dupe on any date
_ss_other_date = [
    evu("Astoria Farmers Market", "Astoria Farmers Market", "2026-09-13", "https://afm.com/"),
    evu("Astoria Farmer's Market", "31st Ave Open Street", "2026-09-13", "https://instagram.com/p/AGG2/"),
]
check("standing supersede rule catches a later date",
      len(apply_dupe_supersedes(_ss_other_date, _ss_rule)) == 1)

# DATE-PAIRED: a standing keeper on ONE date must NOT drop a defer copy on a date the
# keeper doesn't cover (the QED board-game regression: Meetup listed 08-04/08-18, QED's
# venue calendar also had 09-01 — the 09-01 copy is that date's only listing).
_ss_coverage = [
    evu("Weekday Board Games at QED!", "Astoria Board Game Club", "2026-08-04", "https://meetup.com/e/1"),
    evu("Astoria Board Game Club Meetup", "Q.E.D. Astoria", "2026-08-04", "https://qed.com/e/1"),
    evu("Astoria Board Game Club Meetup", "Q.E.D. Astoria", "2026-09-01", "https://qed.com/e/2"),
]
_ss_cov_rule = [{"keep": {"community": "Astoria Board Game Club", "title_contains": "Board Games"},
                 "defer": {"community": "Q.E.D. Astoria", "title_contains": "Board Game"},
                 "reason": "group vs venue double-listing"}]
_ss_cov = apply_dupe_supersedes(_ss_coverage, _ss_cov_rule)
check("standing supersede drops only the same-date defer copy", len(_ss_cov) == 2)
check("standing supersede keeps a defer copy on an uncovered date",
      any(e["date"] == "2026-09-01" for e in _ss_cov))
check("standing supersede keeps the keeper on the covered date",
      any(e["community"] == "Astoria Board Game Club" and e["date"] == "2026-08-04" for e in _ss_cov))

# only logs actual drops, and never drops the keeper itself
_ss_report = []
apply_dupe_supersedes(_ss_events, _ss_rule, _ss_report)
check("supersede logs exactly the one drop", len(_ss_report) == 1)
check("supersede logs event objects (not selectors)",
      _ss_report[0]["dropped"].get("community") == "31st Ave Open Street")

# does NOT touch an unrelated same-date event
_ss_unrelated = apply_dupe_supersedes(
    _ss_events + [evu("Chess Club", "Library", "2026-08-09", "https://lib.com/e/5")], _ss_rule)
check("supersede leaves unrelated events",
      len(_ss_unrelated) == 2 and any(e["title"] == "Chess Club" for e in _ss_unrelated))

# empty/missing selector is a safe no-op (never drops everything)
check("supersede with empty selectors is a no-op",
      len(apply_dupe_supersedes(_ss_events, [{"keep": {}, "defer": {}}])) == 2)

# --- 2026-11-11 dupe-check: community selector resolves venue_aliases (the
# "SingleCut Beersmiths" rule silently missed an ig-parser scrape that came back
# as the bare "SingleCut" because _sel_match compared literal normalized text,
# not venue_key — the same alias table every other venue-scoped pass resolves
# through. A rule written against the canonical spelling must still catch the
# alias spelling, in EITHER direction (keep or defer side). ---
set_venue_aliases({"SingleCut": "SingleCut Beersmiths"})
_alias_rule = [{"keep": {"date": "2026-11-11", "community": "Zero Vision Cinema", "title_contains": "eXistenZ"},
                "defer": {"date": "2026-11-11", "community": "SingleCut Beersmiths", "title_contains": "eXistenZ"},
                "reason": "film series' own listing vs the host venue's IG repost"}]
_alias_events = [
    evu("eXistenZ (1999) | Cronovember on VHS", "Zero Vision Cinema", "2026-11-11",
        "https://www.zerovisioncinema.com/events/68", time="19:30"),
    evu("Cronovember Film Screening: eXistenZ", "SingleCut", "2026-11-11",
        "https://www.instagram.com/p/DfTmci1DrYC/"),
]
_alias_out = apply_dupe_supersedes(_alias_events, _alias_rule)
check("supersede defer selector matches a scrape under a venue alias",
      len(_alias_out) == 1 and _alias_out[0]["community"] == "Zero Vision Cinema")

# and the fallback still holds through the alias: keeper absent -> deferred copy survives
check("supersede alias fallback: deferred copy survives when keeper is gone",
      len(apply_dupe_supersedes([_alias_events[1]], _alias_rule)) == 1)

# safety: aliasing must not bridge two genuinely different venues that merely
# share no relation — a rule for one venue pair leaves an unrelated alias untouched
_alias_unrelated = apply_dupe_supersedes(
    _alias_events + [evu("Chess Club", "Library", "2026-11-11", "https://lib.com/e/9")], _alias_rule)
check("supersede alias fix leaves an unrelated venue's event untouched",
      any(e["title"] == "Chess Club" for e in _alias_unrelated))
set_venue_aliases({})  # reset — later tests assume no alias table installed

# --- 2026-10-14 dupe-check additions ---

# ONE-OFF: Sweet Avenue's own multi-act lineup post vs a second IG post naming the
# venue for just the Alex Coe set (title tokens too different for dedupe_fuzzy: {alex}
# shared, below the >=3 floor). title_contains on both sides keeps the OTHER act on
# the same lineup post (Uncle Bruv) from ever being touched.
_sweet_rule = [{"keep": {"date": "2026-10-17", "community": "Sweet Avenue NYC", "title_contains": "Alex Coe"},
                "defer": {"date": "2026-10-17", "community": "Sweet Avenue Bottle Shop", "title_contains": "Alex Coe"},
                "reason": "one-off: venue's own lineup post vs a second IG post for the same Alex Coe show"}]
_sweet_events = [
    evu("Live Music: Alex Coe (of Lolux)", "Sweet Avenue NYC", "2026-10-17", "https://instagram.com/p/DeNHN8dNscI/"),
    evu("Live Music: Uncle Bruv", "Sweet Avenue NYC", "2026-10-17", "https://instagram.com/p/DeNHN8dNscI/"),
    evu("Alex Coe at Sweet Avenue Bottle Shop", "Sweet Avenue Bottle Shop", "2026-10-17", "https://instagram.com/p/DecBMJ6Rtn0/"),
]
_sweet_out = apply_dupe_supersedes(_sweet_events, _sweet_rule)
check("Sweet Avenue one-off drops only the Alex Coe duplicate", len(_sweet_out) == 2)
check("Sweet Avenue one-off leaves the other act on the lineup post untouched",
      any(e["title"] == "Live Music: Uncle Bruv" for e in _sweet_out))

# STANDING: aggregator's Gantry Park copy vs the conservancy's own listing, date-paired
# so a Gantry event on a date the conservancy doesn't cover is never dropped.
_gantry_rule = [{"keep": {"community": "Hunters Point Parks Conservancy"},
                 "defer": {"community": "Gantry Park, Long Island City"},
                 "reason": "standing: aggregator copy of a program the conservancy lists directly"}]
_gantry_events = [
    evu("The Walk: Umbilical City- Animals and Food Chain", "Hunters Point Parks Conservancy",
        "2026-11-01", "https://www.hunterspointparks.org/events/the-walk-umbilical-city-animals-and-food-chain"),
    evu("The Walk Project: Umbilical City at Gantry Plaza Park in Long Island City",
        "Gantry Park, Long Island City", "2026-11-01",
        "https://www.longislandcityqueens.com/event/the-walk-project-umbilical-city-at-gantry-plaza-park-in-long-island-city/"),
]
check("Gantry standing supersede drops the aggregator's same-date copy",
      len(apply_dupe_supersedes(_gantry_events, _gantry_rule)) == 1)
check("Gantry standing supersede keeps an aggregator event on a date the conservancy doesn't cover",
      len(apply_dupe_supersedes(
          [evu("Some Other Gantry Event", "Gantry Park, Long Island City", "2026-11-08",
               "https://www.longislandcityqueens.com/event/other/")],
          _gantry_rule)) == 1)

# --- Fix #1: apostrophe normalization (possessive folds onto plain form) ---
from scrapers.normalize import dedupe_title_date

check("normalize_title folds apostrophe",
      normalize_title("Astoria Farmer's Market") == normalize_title("Astoria Farmers Market"))
_fm = [
    ev("Astoria Farmers Market", "Astoria Farmers Market", "2026-08-09", "12:30",
       source_url="https://astoriafarmersmarket.com/"),
    ev("Astoria Farmer's Market", "31 Ave Open Street", "2026-08-09", "12:30",
       source_url="https://www.instagram.com/p/AGG1/"),
]
_fm_out = dedupe_title_date(_fm)
check("apostrophe variant dedupes cross-venue to 1", len(_fm_out) == 1)
check("apostrophe merge keeps the first (authoritative) copy",
      _fm_out[0]["community"] == "Astoria Farmers Market")
# no-over-merge: genuinely different markets stay distinct
check("apostrophe fix doesn't merge different titles",
      len(dedupe_title_date([ev("Astoria Farmers Market", "A", "2026-08-09"),
                            ev("Astoria Fish Market", "B", "2026-08-09")])) == 2)
# no-over-merge: dropping an apostrophe can fuse a contraction into a real word
# ("He'll" -> "hell"), but that's only ONE token — it must not merge two otherwise
# different same-venue same-time events through the fuzzy/subset passes.
check("apostrophe-fusion token doesn't merge different events",
      len(dedupe_fuzzy([
          ev("He'll Return: Halloween Standup", "The Club", "2026-10-31", "20:00"),
          ev("Hell Night Haunted Maze", "The Club", "2026-10-31", "20:00"),
      ])) == 2)

# --- dotted acronym venue key: "Q.E.D. Astoria" == "QED Astoria" ----------------
# _normalize_text turns each period into a space, so QED's own page ("Q.E.D. Astoria") keyed
# differently from an IG/aggregator copy ("QED Astoria") and every venue-scoped pass
# split them. The acronym fold in venue_key collapses "q e d" -> "qed".
from scrapers.normalize import venue_key

check("dotted acronym keys same as undotted",
      venue_key("Q.E.D. Astoria") == venue_key("QED Astoria") == "qed")
_qed = [
    ev("The Queens Poet - A Poetry, Singer/Songwriter & Spoken Word Open Mic",
       "Q.E.D. Astoria", "2026-08-01", "15:30"),
    ev("The Queens Poet Open Mic", "QED Astoria", "2026-08-01", "15:30"),
]
_qed_out = dedupe_subset(_qed)
check("acronym venue variants collapse the same open mic to one", len(_qed_out) == 1)
check("acronym collapse keeps the fuller title",
      _qed_out[0]["title"].startswith("The Queens Poet - A Poetry"))
# SAFETY: different acronyms must NOT collapse to the same key
check("different acronyms stay separate keys",
      venue_key("A.B.C. Hall") != venue_key("X.Y.Z. Hall"))
# SAFETY: same-venue but genuinely different events must still stay separate
check("acronym fold doesn't merge different events at one venue",
      len(dedupe([ev("Board Game Night", "Q.E.D. Astoria", "2026-08-01", "18:30"),
                  ev("Standup Comedy Show", "QED Astoria", "2026-08-01", "20:00")])) == 2)

# --- "Open Streets" plural == "Open Street" for venue keying --------------------
# NYC's program is "Open Streets"; IG captions name the same block both ways. On
# 2026-11-01 the 31st Ave Open Street's own post ("31st Ave Open Street Astoria":
# 'Calligraphy Workshop' 14:00) and the instructor's post ("31st Ave Open Streets":
# 'Japanese Calligraphy Workshop with Taisan Tanaka' 14:00) keyed as two venues, so
# the subset pass never compared them and both shipped.
check("open streets plural keys same as singular",
      venue_key("31st Ave Open Streets") == venue_key("31st Ave Open Street Astoria")
      == venue_key("31st Ave Open Street"))
_os = [
    ev("Calligraphy Workshop", "31st Ave Open Street Astoria", "2026-11-01", "14:00"),
    ev("Japanese Calligraphy Workshop with Taisan Tanaka", "31st Ave Open Streets",
       "2026-11-01", "14:00"),
]
_os_out = dedupe_subset(_os)
check("open-streets plural variants collapse the same workshop to one", len(_os_out) == 1)
check("open-streets collapse keeps the fuller title",
      _os_out[0]["title"].startswith("Japanese Calligraphy"))
# SAFETY: the plural fold must not merge DIFFERENT numbered streets' open streets
check("plural fold keeps different streets separate",
      len(dedupe_subset([ev("Yoga", "31st Ave Open Streets", "2026-08-01", "10:00"),
                         ev("Yoga", "34th Ave Open Street", "2026-08-01", "10:00")])) == 2)
# SAFETY: same block + minute, unrelated titles from DIFFERENT sources stay separate
# (the token passes need a subset/strong overlap; the fold only lets them compare)
_os_pair = [ev("Halloween Candy + Dog Treats", "31st Ave Open Street Astoria",
               "2026-11-01", "13:00"),
            ev("Astoria Anime Fest - Episode One", "31st Ave Open Streets",
               "2026-11-01", "13:00")]
check("plural fold doesn't merge unrelated titles via the token passes",
      len(dedupe_fuzzy(dedupe_subset(dedupe(_os_pair)))) == 2)
# ...but the SAME account's festival-schedule slot and its own festival post, at the
# same start minute, now share a venue key, so dedupe_same_account folds the schedule
# slot ("Halloween Candy" was standing in for @astoriaanimefest's 13:00 'Astoria Anime
# Fest' line) into the umbrella listing, keeping the fuller title.
_os_acct = dedupe_same_account([
    iga("Halloween Candy + Dog Treats", "31st Ave Open Street Astoria", "2026-11-01",
        "13:00", "astoriaanimefest"),
    iga("Astoria Anime Fest - Episode One", "31st Ave Open Streets", "2026-11-01",
        "13:00", "astoriaanimefest")])
check("same-account open-streets variants fold to the umbrella post",
      len(_os_acct) == 1 and _os_acct[0]["title"].startswith("Astoria Anime Fest"))

# --- "Ave" == "Avenue" for venue keying -----------------------------------------
# 2026-10-31: the official 31st Ave Open Street page lists 'Carlita's Rainbow
# Brush' at 12:30 while an ig-events extraction attributes the same post to
# "31st Avenue Open Streets" (the spelled-out abbreviation, on top of the already-
# folded plural), so the venue key split and dedupe_fuzzy never got to compare the
# two titles at all.
check("'Avenue' keys the same as 'Ave'",
      venue_key("31st Avenue Open Streets") == venue_key("31st Ave Open Street"))
_ave = [
    ev("Carlita's Rainbow Brush", "31st Ave Open Street", "2026-10-31", "12:30"),
    ev("Face Painting with Carlita's Rainbow Brush", "31st Avenue Open Streets",
       "2026-10-31", "12:30"),
]
_ave_out = dedupe_fuzzy(_ave)
check("Ave/Avenue variants let dedupe_fuzzy collapse the face-painting dup to one",
      len(_ave_out) == 1)
check("Ave/Avenue collapse keeps the fuller title",
      _ave_out[0]["title"] == "Face Painting with Carlita's Rainbow Brush")
# SAFETY: the abbreviation fold must not merge DIFFERENT venues that happen to
# contain the word "Avenue"/"Ave"
check("avenue fold keeps unrelated same-named venues separate",
      len(dedupe_fuzzy(dedupe_subset([
          ev("Live Music: Alex Coe (of Lolux)", "Sweet Avenue NYC", "2026-10-17", "20:00"),
          ev("Trivia Night", "Sweet Ave Bottle Shop", "2026-10-17", "20:00")]))) == 2)

# --- 2026-11-12 dupe-check: two more Q-Center groups re-posted by the QNS aggregator
# under the relabelled venue "NY LGBT Network Queens LGBT Center" (same cross-venue-
# label problem as the existing "Spill the T" supersede in sources.json) -------------
_oldschool_rule = [{"keep": {"community": "Queens LGBT Center (Q-Center)", "title_contains": "Old School"},
                     "defer": {"community": "NY LGBT Network Queens LGBT Center", "title_contains": "Old School"},
                     "reason": "centre's own listing vs QNS aggregator relabel"}]
_oldschool_events = [
    evu("Old School: HIV Long-Term Survivors (18+) (In-Person)", "Queens LGBT Center (Q-Center)",
        "2026-11-11", "https://lgbtnetwork.org/events/old-school-hiv-long-term-survivors-18-in-person-2/",
        time="18:30"),
    evu("Old School: HIV Long Term Survivors Group❤️ (18+)", "NY LGBT Network Queens LGBT Center",
        "2026-11-11", "https://events.qns.com/event/old-school-hiv-long-term-survivors-group%e2%9d%a4%ef%b8%8f-18/",
        time="18:30"),
]
_oldschool_out = apply_dupe_supersedes(_oldschool_events, _oldschool_rule)
check("Old School supersede drops the QNS aggregator copy",
      len(_oldschool_out) == 1 and _oldschool_out[0]["community"] == "Queens LGBT Center (Q-Center)")
check("Old School supersede fallback: aggregator copy survives when the centre's own listing is gone",
      len(apply_dupe_supersedes([_oldschool_events[1]], _oldschool_rule)) == 1)
check("Old School supersede leaves other Q-Center groups untouched",
      any(e["title"] == "Spill the T" for e in apply_dupe_supersedes(
          _oldschool_events + [evu("Spill the T", "NY LGBT Network Queens LGBT Center",
                                    "2026-11-11", "https://events.qns.com/e/spill")],
          _oldschool_rule)))

_queeryouth_rule = [{"keep": {"community": "Queens LGBT Center (Q-Center)", "title_contains": "Queer Youth Group"},
                      "defer": {"community": "NY LGBT Network Queens LGBT Center",
                                "title_contains": "Queer Youth Group"},
                      "reason": "centre's own listing vs QNS aggregator relabel"}]
_queeryouth_events = [
    evu("Queens Queer Youth Group (13-18) (In-Person)", "Queens LGBT Center (Q-Center)",
        "2026-11-13", "https://lgbtnetwork.org/events/queens-queer-youth-group-13-18-in-person-5/",
        time="15:00"),
    evu("Queens Queer Youth Group \U0001f913 (ages 13 – 18)", "NY LGBT Network Queens LGBT Center",
        "2026-11-13", "https://events.qns.com/event/queens-queer-youth-group-%f0%9f%a4%93-ages-13-18/",
        time="15:00"),
]
_queeryouth_out = apply_dupe_supersedes(_queeryouth_events, _queeryouth_rule)
check("Queer Youth Group supersede drops the QNS aggregator copy",
      len(_queeryouth_out) == 1 and _queeryouth_out[0]["community"] == "Queens LGBT Center (Q-Center)")
check("Queer Youth Group supersede fallback: aggregator copy survives when the centre's own listing is gone",
      len(apply_dupe_supersedes([_queeryouth_events[1]], _queeryouth_rule)) == 1)

# 2026-12-28: the QNS relabel again, for nine more programs whose titles share too little to
# match ("GAYme Night: Solstice Showdown" vs "Gayme Night"). One venue-wide standing rule
# with `same_time` replaces a rule per program title.
_qc_rule = [{"keep": {"community": "Queens LGBT Center (Q-Center)", "source_url": "lgbtnetwork.org"},
             "defer": {"community": "NY LGBT Network Queens LGBT Center", "source_url": "events.qns.com"},
             "same_time": True, "reason": "centre's own listing vs QNS aggregator relabel"}]

def _qc(title, date, time, own=True):
    return evu(title, "Queens LGBT Center (Q-Center)" if own else "NY LGBT Network Queens LGBT Center",
               date, "https://lgbtnetwork.org/events/x/" if own else "https://events.qns.com/event/x/", time=time)

_qc_own = _qc("GAYme Night: Solstice Showdown (18+) (In Person)", "2026-12-28", "18:30")
_qc_agg = _qc("Gayme Night\U0001f0cf(18+)", "2026-12-28", "18:30", own=False)
check("same_time supersede drops the aggregator copy at the same date + minute",
      apply_dupe_supersedes([_qc_agg, _qc_own], _qc_rule) == [_qc_own])
check("same_time supersede keeps an aggregator event at another time that day",
      len(apply_dupe_supersedes([_qc_own, _qc("Q Lounge", "2026-12-28", "15:30", own=False)], _qc_rule)) == 2)
check("same_time supersede keeps an aggregator event on another date",
      len(apply_dupe_supersedes([_qc_own, _qc("Gayme Night", "2026-12-29", "18:30", own=False)], _qc_rule)) == 2)
check("same_time supersede treats a missing time as no match",
      len(apply_dupe_supersedes([_qc("A", "2026-12-28", None), _qc("B", "2026-12-28", None, own=False)],
                                _qc_rule)) == 2)
check("same_time supersede fallback: aggregator copy survives without the centre's listing",
      apply_dupe_supersedes([_qc_agg], _qc_rule) == [_qc_agg])

# --- host venue lists a visiting series by the SERIES' NAME -------------------------
# 2026-10-12: The Ditty's monthly-events page lists 'Astoria Horror Club' at 19:00 while
# the club's own site lists that night's film, 'The Descent (2005)', at The Ditty, 19:00.
# No title token is shared, so only the title==community bridge sees it.
def evl(title, community, date, time, location=None):
    e = ev(title, community, date, time)
    e["location"] = location
    return e

_pres = dedupe_presenter_listing([
    evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
    evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00",
        "The Ditty, 35-03 Ditmars Blvd, Astoria, NY 11105"),
])
check("host's series-name listing folds onto the presenter's own film listing",
      len(_pres) == 1 and _pres[0]["title"] == "The Descent (2005)")
# SAFETY: a different start minute is a different night/slot -> keep both
check("presenter fold needs the exact same minute",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "21:00", "The Ditty")])) == 2)
# SAFETY: the presenter's event must be AT the host venue (same series elsewhere that night)
check("presenter fold needs the presenter located at the host",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "Q.E.D. Astoria"),
          evl("Astoria Horror Club", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: a one-word generic title ('Trivia') never bridges to a community named 'Trivia'
check("presenter fold ignores one-word titles",
      len(dedupe_presenter_listing([
          evl("Quiz Night Finals", "Trivia", "2026-10-12", "19:00", "The Ditty"),
          evl("Trivia", "The Ditty", "2026-10-12", "19:00", "The Ditty")])) == 2)
# SAFETY: an unrelated title at the host never folds (title must EQUAL the community)
check("presenter fold needs title == presenter's community",
      len(dedupe_presenter_listing([
          evl("The Descent (2005)", "Astoria Horror Club", "2026-10-12", "19:00", "The Ditty"),
          evl("Astoria Horror Club Halloween Party", "The Ditty", "2026-10-12", "19:00",
              "The Ditty")])) == 2)

print("\nall dedupe tests passed")

# split_second_showings: a source's later same-night showings sit out dedupe (QED, 2026-11-28)
from scrapers.normalize import split_second_showings

_Q = "http://qedastoria.com/products/open-mic"
_a = ev("Open Mic", "Q.E.D. Astoria", "2026-12-02", "18:00", source_url=_Q + "?event=2026-12-02T18:00:00")
_b = ev("Open Mic", "Q.E.D. Astoria", "2026-12-02", "21:15", source_url=_Q + "?event=2026-12-02T21:15:00")
_m, _x = split_second_showings([_a, _b])
check("split: the late show off the same page is set aside", _m == [_a] and _x == [_b])
_m, _x = split_second_showings([ev("Open Mic", "Q.E.D. Astoria", "2026-12-02", "19:00", source_url="manual"),
                                ev("Open Mic", "Q.E.D. Astoria", "2026-12-02", "19:30", source_url=_Q)])
check("split: different sources at different times are NOT split (dedupe decides)", _x == [])
_m, _x = split_second_showings([_a, dict(_a)])
check("split: an exact repeat stays in main for dedupe to merge", len(_m) == 2 and _x == [])
_m, _x = split_second_showings([_a, ev("Open Mic", "Q.E.D. Astoria", "2026-12-02", None, source_url=_Q)])
check("split: a row with no time is never set aside", _x == [])
_m, _x = split_second_showings([_a, ev("Open Mic", "Q.E.D. Astoria", "2026-12-03", "21:15",
                                       source_url=_Q + "?event=2026-12-03T21:15:00")])
check("split: a different date is not a second showing", _x == [])
print("split_second_showings checks passed")

# cap_series counts dates, not rows: both showings on a kept night survive
from scrapers.normalize import cap_series

_rows = [ev("Open Mic", "QED", f"2026-12-{d:02d}", "18:00") for d in range(1, 11)]
_rows.insert(1, ev("Open Mic", "QED", "2026-12-01", "21:15"))
_kept, _trim = cap_series(_rows, max_per=8)
check("cap_series: 8 dates kept, second showing on a kept date survives",
      len(_kept) == 9 and len({e["date"] for e in _kept}) == 8 and _trim == 2)
_kept, _trim = cap_series([ev("Yoga", "Park", f"2026-12-{d:02d}", "09:00") for d in range(1, 21)])
check("cap_series: a daily series is still capped at 8", len(_kept) == 8 and _trim == 12)
print("cap_series date-cap checks passed")

# check_dupes must not flag a second showing off one page (else the dupe job re-merges it)
from scrapers.normalize import is_second_showing

check("is_second_showing: matinee + evening off one page", is_second_showing(_a, _b))
check("is_second_showing: different pages are not", not is_second_showing(
    _a, ev("Open Mic", "Q.E.D. Astoria", "2026-12-02", "21:15", source_url="https://x.org/e")))
print("is_second_showing checks passed")

# --- dedupe_presenter_listing: mutual cross-post bridge (2026-12-06 Astoria Trash
# Club / VIVA cleanup) -- two different organizers each name the OTHER's community
# in their own title, with no single-direction title==community match.
_ATC_FEED = ("https://calendar.google.com/calendar/ical/"
             "cf52c6219637f3ea4bb5f6b054ca79010b903789fc125a0d60b7aeb7f7b5d2ff"
             "%40group.calendar.google.com/public/basic.ics")
_atc = ev("Viva - clean up", "Astoria Trash Club", "2026-12-06", "15:00",
          source_url=_ATC_FEED, confidence="high")
_viva = ev("Astoria Trash Club Cleanup", "VIVA", "2026-12-06", "15:00",
           source_url="https://www.instagram.com/p/Dgc4xPUnPpD/", confidence="high")
_mutual = dedupe_presenter_listing([_atc, _viva])
check("mutual cross-post (Trash Club / VIVA) merges to one",
      len(_mutual) == 1 and _mutual[0]["title"] == "Viva - clean up")
check("mutual cross-post keeps the organizer's own feed over the venue's IG repost "
      "even though both sides carry 'high' confidence",
      _mutual[0]["community"] == "Astoria Trash Club")

# SAFETY: a social-permalink copy can still win on confidence when the OTHER side is
# also a social permalink (no feed on either side) -- falls through to confidence,
# then to the fuller title.
_both_social = dedupe_presenter_listing([
    ev("Viva - clean up", "Astoria Trash Club", "2026-12-06", "15:00",
       source_url="https://www.instagram.com/p/AAAA/", confidence="medium"),
    ev("Astoria Trash Club Cleanup", "VIVA", "2026-12-06", "15:00",
       source_url="https://www.instagram.com/p/BBBB/", confidence="high"),
])
check("mutual cross-post, both social: higher confidence wins",
      len(_both_social) == 1 and _both_social[0]["community"] == "VIVA")

# SAFETY: same-venue pairs are not this pass's job (dedupe_fuzzy/subset/primary handle
# same-venue collapses) -- a mutual mention at ONE venue must not be touched here.
check("mutual cross-post bridge needs cross-venue (same venue -> untouched)",
      len(dedupe_presenter_listing([
          ev("Viva - clean up", "Astoria Trash Club", "2026-12-06", "15:00"),
          ev("Astoria Trash Club Cleanup", "Astoria Trash Club", "2026-12-06", "15:00"),
      ])) == 2)

# SAFETY: a ONE-SIDED mention (aggregator names the host venue, host never names the
# aggregator back) must NOT merge -- that is dedupe_primary/prefer_primary_over_curator's
# job, not this bridge's.
check("mutual cross-post bridge needs BOTH directions named (one-sided -> untouched)",
      len(dedupe_presenter_listing([
          ev("Comedy Night at Grove 34", "Old Astoria Neighborhood Association (OANA)",
             "2026-12-04", "21:30"),
          ev("Special Night of Comedy at Grove 34", "Grove 34", "2026-12-04", "21:30"),
      ])) == 2)

# SAFETY: a shared GENERIC word only (no real identity bridge, e.g. both communities'
# significant-token sets are empty after stopword stripping) never merges.
check("mutual cross-post bridge needs non-empty significant tokens on both communities",
      len(dedupe_presenter_listing([
          ev("Trivia Night", "The Bar", "2026-12-06", "20:00"),
          ev("Trivia at The Bar", "Trivia Night Co", "2026-12-06", "20:00"),
      ])) == 2)
print("dedupe_presenter_listing mutual cross-post checks passed")
