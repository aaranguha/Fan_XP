"""
College football (bowl season 2026-27): event list, per-game runner helpers
and the dashboard builder. No network: Supabase and Ticketmaster aren't
touched.
"""

import cfb_events
import cfb_run_game
import generate_cfb_dashboard as dash


def test_every_event_has_unique_slug_and_tm_id():
    slugs = [e["slug"] for e in cfb_events.CFB_EVENTS]
    ids = [e["tm_id"] for e in cfb_events.CFB_EVENTS]
    assert len(slugs) == len(set(slugs)) and len(ids) == len(set(ids))


def test_events_on_matches_by_date():
    jan1 = {e["slug"] for e in cfb_events.events_on("2027-01-01")}
    assert {"cotton-bowl", "peach-bowl", "rose-bowl"} <= jan1
    assert cfb_events.events_on("2027-03-01") == []


def test_matchup_parsing():
    assert cfb_run_game.matchup({"name": "CFP Quarterfinal at the Vrbo Fiesta Bowl: Miami vs Utah"}, "x") == "Miami vs Utah"
    assert cfb_run_game.matchup({"name": "82nd Annual TaxSlayer Gator Bowl - Louisville vs Auburn"}, "x") == "Louisville vs Auburn"
    assert cfb_run_game.matchup({"name": "Chick-fil-A Peach Bowl"}, "Peach Bowl") == "Chick-fil-A Peach Bowl"


def test_event_url_falls_back_to_event_id():
    assert cfb_run_game.event_url({"id": "Z7r", "url": "https://www.ticketweb.com/x"}) == "https://www.ticketmaster.com/event/Z7r"
    assert cfb_run_game.event_url({"id": "Z7r", "url": "https://www.ticketmaster.com/a/event/1"}).startswith("https://www.ticketmaster.com/a")


def test_game_meta_uses_event_slug_as_home_team():
    ev = cfb_events.get_event("fiesta-bowl")
    event = {"name": "CFP Quarterfinal at the Vrbo Fiesta Bowl: Miami vs Utah",
             "dates": {"start": {"localDate": "2026-12-30", "localTime": "17:30:00"}},
             "_embedded": {"venues": [{"name": "State Farm Stadium", "city": {"name": "Glendale"}}]}}
    meta = cfb_run_game.game_meta(event, ev)
    assert meta["home_team"] == "fiesta-bowl" and meta["opponent"] == "Miami vs Utah"
    assert meta["day_of_week"] == "Wednesday" and meta["tipoff_local"] == "17:30"


def test_summarize_game_totals_sections_and_recapture():
    game = {"home_team": "peach-bowl", "opponent": "A vs B", "game_date": "2027-01-01", "arena": "MBS"}
    rows = [{"section": "112", "row": "5", "seat": str(i), "price_usd": "200"} for i in range(1, 11)]
    rows += [{"section": "320", "row": "2", "seat": "1", "price_usd": "60"}]
    g = dash.summarize_game(game, rows, pre=500, half=300)
    assert g["empty"] == 11 and g["value"] == 2060 and g["cfp"] is True
    assert g["sections"][0] == {"section": "112", "seats": 10, "value": 2000}
    assert g["seats"][0][3] == 200.0
    # 11 seats * 10% * 30% = 0.33 filled, at (avg $187.27 * 1/4 + $35)
    assert g["recapture"]["filled"] == 0.3


def test_build_html_embeds_data_and_upcoming_list():
    html = dash.build_html([], "now")
    assert "Sold, but empty" in html and '"games":[]' in html
    assert "Fiesta Bowl" in html  # listed as upcoming
    assert "—" not in html  # site copy: no em dashes
