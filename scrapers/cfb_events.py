"""
cfb_events.py

The college football games we track, by Ticketmaster event. Bowls and
playoff games are at neutral sites, so they're listed per event rather than
per home team (unlike nfl_teams.py). Added 2026-12-22 to build college data
for a Georgia Tech design-partner pitch: all CFP games plus the big bowls.

`date` is the local (ET for scheduling purposes) game day that nfl_runner.py
matches against; the exact kickoff comes from Ticketmaster at run time.
Add the national championship here once its Ticketmaster event exists.
"""

CFB_EVENTS = [
    # College Football Playoff
    {"slug": "fiesta-bowl",    "tm_id": "Z7r9jZ1A7xkGx",   "date": "2026-12-30", "label": "CFP Quarterfinal: Fiesta Bowl",  "cfp": True},
    {"slug": "cotton-bowl",    "tm_id": "Z7r9jZ1A70oGF",   "date": "2027-01-01", "label": "CFP Quarterfinal: Cotton Bowl",  "cfp": True},
    {"slug": "peach-bowl",     "tm_id": "vvG1zZ_FN33LRm",  "date": "2027-01-01", "label": "CFP Quarterfinal: Peach Bowl",   "cfp": True},
    {"slug": "rose-bowl",      "tm_id": "vvG1iZ_o4q_sQU",  "date": "2027-01-01", "label": "CFP Quarterfinal: Rose Bowl",    "cfp": True},
    {"slug": "orange-bowl",    "tm_id": "vvG1VZ_Ke780km",  "date": "2027-01-14", "label": "CFP Semifinal: Orange Bowl",     "cfp": True},
    {"slug": "sugar-bowl",     "tm_id": "G5viZ_5SfrnOS",   "date": "2027-01-15", "label": "CFP Semifinal: Sugar Bowl",      "cfp": True},
    # Big bowls
    # Pinstripe Bowl dropped: its Ticketmaster page never loads seat inventory
    # (smoke-tested 2026-12-22), so it can't be scraped.
    {"slug": "dukes-mayo-bowl","tm_id": "G5eVZ_p9o2R3I",   "date": "2026-12-26", "label": "Duke's Mayo Bowl", "cfp": False},
    {"slug": "holiday-bowl",   "tm_id": "vvG1IZ_8wsJ5Y7",  "date": "2026-12-28", "label": "Holiday Bowl",     "cfp": False},
    {"slug": "pop-tarts-bowl", "tm_id": "17FOv0G65MKbb9V", "date": "2026-12-29", "label": "Pop-Tarts Bowl",   "cfp": False},
    {"slug": "alamo-bowl",     "tm_id": "G5dIZ_2WTYPKC",   "date": "2026-12-29", "label": "Alamo Bowl",       "cfp": False},
    {"slug": "gator-bowl",     "tm_id": "1AeFZ_FGkYwebsu", "date": "2026-12-30", "label": "Gator Bowl",       "cfp": False},
    {"slug": "music-city-bowl","tm_id": "Z7r9jZ1A7Pk0o",   "date": "2026-12-30", "label": "Music City Bowl",  "cfp": False},
    {"slug": "reliaquest-bowl","tm_id": "vvG1VZ_p1osKJt",  "date": "2026-12-31", "label": "ReliaQuest Bowl",  "cfp": False},
    {"slug": "las-vegas-bowl", "tm_id": "17AYv0G6G9NWBg3", "date": "2026-12-31", "label": "Las Vegas Bowl",   "cfp": False},
    {"slug": "citrus-bowl",    "tm_id": "17FOv0G61k-rUyx", "date": "2027-01-02", "label": "Citrus Bowl",      "cfp": False},
]

BY_SLUG = {e["slug"]: e for e in CFB_EVENTS}


def events_on(day: str) -> list[dict]:
    """The tracked college games on a given day (YYYY-MM-DD)."""
    return [e for e in CFB_EVENTS if e["date"] == day]


def get_event(slug: str) -> dict:
    if slug not in BY_SLUG:
        raise KeyError(f"Unknown college event '{slug}'. Known: {', '.join(BY_SLUG)}")
    return BY_SLUG[slug]
