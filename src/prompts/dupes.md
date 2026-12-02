You are auditing a community events calendar for DUPLICATE listings — the same
real-world event listed more than once. Below is a set of events grouped by date,
each with an index. Identify groups of events that are the SAME real-world event.

An event is a duplicate of another when it is the same happening: same organizer
or venue, same date, same actual event — even if the title wording, the listing
venue, or the source differ. Common cases:
- a subtitle/wording variant of the same event ("Trivia" vs "Trivia Night | Prizes!")
- an event listed by both the host group AND the venue it happens at
- an aggregator re-posting an event that the venue itself also posted

Be CONSERVATIVE. Do NOT group events that merely share a category or activity:
- Different instances of a recurring series are NOT duplicates.
- Similar-but-distinct events are NOT duplicates. Example: "Kids Art Class" and
  "Kids Music Class" at the same venue are DIFFERENT events, not duplicates.
- If two events might just be different things that sound alike, do NOT group them.

Return ONLY a JSON array. Each element is one duplicate group:
[
  {
    "members": [<indexes of the duplicate events>],
    "keep": <index of the member with the most authoritative/complete listing>,
    "generalizable": <true if a general title/venue rule could catch this class of
                      dup; false if it's a one-off only a manual override can fix>,
    "reason": "<one sentence: why these are the same real-world event>"
  }
]
If there are no duplicates, return [].

EVENTS:
