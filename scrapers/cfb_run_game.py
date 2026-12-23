"""
cfb_run_game.py

Game-day runner for one college football game (a bowl or CFP game from
cfb_events.py). Same method and gates as nfl_run_game.py, reused directly:

  1. Look up the event on Ticketmaster by its id (neutral-site games have no
     "home team" to search by).
  2. Sleep until kickoff - 60 min -> pre-game snapshot (refused within 20 min
     of kickoff, retried while the window allows).
  3. Sleep until kickoff + 45 min -> second snapshot. No live clock: ESPN's
     scoreboard isn't reliable from the runner, and TM takes listings down
     about an hour after the start, so the fixed NFL timing applies.
  4. evaluate_snapshot_quality() gates, then record no-shows with
     league="cfb" and send one Telegram outcome message.

Usage:
    python cfb_run_game.py <event_slug>      e.g. python cfb_run_game.py fiesta-bowl
"""

import paths

import json
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

import supabase_client
from cfb_events import get_event
from compare_snapshots import load_csv, save_no_shows, print_report
from nfl_run_game import (
    HALFTIME_FALLBACK_MIN,
    MIN_HALFTIME_RATIO,
    MIN_PREGAME_LEAD_MIN,
    PRE_GAME_OFFSET_MIN,
    evaluate_snapshot_quality,
    get_kickoff_utc,
    run_pre_game_with_retry,
    run_snapshot,
    sleep_until,
)
from telegram_notify import send_telegram

LEAGUE = "cfb"


def fetch_event(tm_id: str, retries: int = 3) -> dict:
    """The Ticketmaster Discovery event for `tm_id`, retrying network errors."""
    key = os.getenv("TICKETMASTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("TICKETMASTER_API_KEY not set")
    for attempt in range(retries):
        try:
            resp = requests.get(f"https://app.ticketmaster.com/discovery/v2/events/{tm_id}.json",
                                params={"apikey": key}, timeout=20)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(30 * (attempt + 1))


def event_url(event: dict) -> str:
    url = event.get("url") or ""
    if "ticketmaster.com" not in url:
        url = f"https://www.ticketmaster.com/event/{event['id']}"
    return url


def matchup(event: dict, label: str) -> str:
    """'Miami vs Utah' out of 'CFP Quarterfinal at the Vrbo Fiesta Bowl: Miami vs Utah'."""
    name = event.get("name", "")
    if ":" in name:
        tail = name.rsplit(":", 1)[1].strip()
        if tail:
            return tail
    if " - " in name:
        return name.split(" - ", 1)[1].strip()
    return name or label


def game_meta(event: dict, ev: dict) -> dict:
    start = event.get("dates", {}).get("start", {})
    venue = (event.get("_embedded", {}).get("venues") or [{}])[0]
    game_dt = start.get("localDate", ev["date"])
    try:
        dow = datetime.strptime(game_dt, "%Y-%m-%d").strftime("%A")
    except ValueError:
        dow = ""
    return {
        "home_team":    ev["slug"],
        "opponent":     matchup(event, ev["label"]),
        "game_date":    game_dt,
        "day_of_week":  dow,
        "tipoff_local": (start.get("localTime") or "")[:5],
        "arena":        venue.get("name", ""),
        "city":         venue.get("city", {}).get("name", ""),
    }


def notify(message: str) -> None:
    """One Telegram outcome message per college game (founder's choice, 2026-12-22)."""
    send_telegram(message)


def main():
    load_dotenv()
    if len(sys.argv) != 2:
        print("Usage: python cfb_run_game.py <event_slug>")
        sys.exit(1)

    ev = get_event(sys.argv[1])
    event = fetch_event(ev["tm_id"])
    url = event_url(event)
    meta = game_meta(event, ev)
    label = f"{ev['label']} ({meta['opponent']}, {meta['game_date']})"

    gdir = os.path.join(paths.games_dir("cfb", ev["slug"]), meta["game_date"])
    os.makedirs(gdir, exist_ok=True)
    pg_csv, ht_csv, ns_csv = (os.path.join(gdir, f) for f in ("pre_game.csv", "halftime.csv", "no_shows.csv"))
    done = os.path.join(gdir, ".scrape_complete")
    if os.path.isfile(done):
        print(f"  {label} already scraped - skipping.")
        return
    with open(os.path.join(gdir, "game_meta.json"), "w", encoding="utf-8") as f:
        json.dump({**meta, "league": LEAGUE, "tm_id": ev["tm_id"]}, f, indent=2)
    game_id = supabase_client.upsert_game(meta, league=LEAGUE)

    kickoff = get_kickoff_utc(event)
    pre_game_time = kickoff - timedelta(minutes=PRE_GAME_OFFSET_MIN)
    profile = f"cfb-{ev['slug']}"
    print(f"\n  Game:            {event.get('name')}  ({meta['game_date']}, {meta['arena']})")
    print(f"  Kick-off:        {kickoff.strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"  Pre-game scrape: {pre_game_time.strftime('%H:%M UTC')}")
    print(f"  Second scrape:   {HALFTIME_FALLBACK_MIN} min after kick-off")
    print(f"  Data folder:     {gdir}/\n")

    sleep_until(pre_game_time, "pre_game")
    lead_s = (kickoff - datetime.now(timezone.utc)).total_seconds() - MIN_PREGAME_LEAD_MIN * 60
    if lead_s <= 0 and not os.path.isfile(pg_csv):
        msg = (f"{label}: NOT scraped. The runner started too late for a real pre-game "
               f"baseline (kick-off {kickoff.strftime('%H:%M UTC')}). Nothing recorded.")
        print(f"  {msg}")
        notify(f"❌ {msg}")
        Path(done).touch()
        return
    jitter = random.randint(0, max(0, min(240, int(lead_s))))
    if jitter:
        print(f"  [jitter] Waiting {jitter}s before scrape...")
        time.sleep(jitter)

    try:
        pre_rows = run_pre_game_with_retry(event, url, pg_csv, profile, kickoff)
        supabase_client.insert_listings(game_id, pre_rows, "pre_game", ev["slug"], meta["game_date"], league=LEAGUE)
    except Exception as e:
        notify(f"❌ {label}: NOT scraped. Pre-game scrape failed: {e}")
        raise

    sleep_until(kickoff + timedelta(minutes=HALFTIME_FALLBACK_MIN), "halftime")
    time.sleep(random.randint(0, 45))
    try:
        ht_rows = run_snapshot(event, url, "halftime", ht_csv, profile)
        supabase_client.insert_listings(game_id, ht_rows, "halftime", ev["slug"], meta["game_date"], league=LEAGUE)
    except Exception as e:
        notify(f"❌ {label}: NOT scraped. Second scrape failed: {e}")
        raise

    pre_rows = load_csv(pg_csv) if os.path.isfile(pg_csv) else []
    ht_rows = load_csv(ht_csv) if os.path.isfile(ht_csv) else []
    evaluation = evaluate_snapshot_quality(pre_rows, ht_rows)

    if evaluation.verdict == "no_pregame":
        notify(f"❌ {label}: NOT scraped. Pre-game scrape found 0 listings. Nothing recorded.")
    elif evaluation.verdict == "marketplace_collapsed":
        notify(f"⚠️ {label}: scraped ({len(pre_rows)} pre-game, {len(ht_rows)} second) but no-shows "
               f"NOT recorded: listings fell below {MIN_HALFTIME_RATIO:.0%} of pre-game, likely TM "
               f"closing the marketplace, not real no-shows.")
    elif evaluation.verdict == "impossible_no_shows":
        notify(f"⚠️ {label}: scraped but no-shows NOT recorded: {len(evaluation.no_shows)} exceeds "
               f"the smaller snapshot, almost certainly mismatched snapshots.")
    else:
        no_shows = evaluation.no_shows
        save_no_shows(no_shows, ns_csv)
        supabase_client.insert_no_shows(game_id, no_shows, ev["slug"], meta["game_date"], league=LEAGUE)
        print_report(pre_rows, ht_rows, no_shows, ns_csv)
        value = sum(float(r.get("price_usd") or 0) for r in no_shows)
        notify(f"✅ {label}: scraped. {len(pre_rows):,} seats listed pre-game, {len(ht_rows):,} at the "
               f"second snapshot, {len(no_shows):,} no-shows recorded (${value:,.0f} in listed value).")
    Path(done).touch()


if __name__ == "__main__":
    main()
