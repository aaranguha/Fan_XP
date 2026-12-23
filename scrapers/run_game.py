"""
run_game.py

Automated game-day runner. Call once on game day and it handles everything:
  1. Look up the next home game for the given team (1 TM API call total).
  2. Sleep until 1hr before tip-off → scrape pre_game snapshot.
  3. Poll the live NBA game clock every 30s → scrape the second snapshot
     when Q2 hits ≤6 min remaining (falls back to 40 min after tip-off if
     live data is unavailable).
  4. Gate the snapshot pair (same checks as NFL), record no-shows, and send
     one Telegram outcome message for teams in NBA_TELEGRAM_TEAMS.

Usage:
    python run_game.py <team_slug>

    e.g.  python run_game.py warriors
          python run_game.py lakers

Keep the terminal open. Your machine just needs to stay awake.
"""

import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta

from dotenv import load_dotenv

from teams import get_team, game_dir, pre_game_csv, halftime_csv, no_shows_csv, data_dir, team_draw_score, slug_from_fullname, TEAMS
import supabase_client
from fetch_listings import (
    find_next_home_game,
    scrape_listings,
    scrape_from_endpoints,
    refresh_endpoints,
    launch_browser_session,
    close_browser_session,
    parse_facet,
    parse_seats,
    build_rows_from_embedded_offers,
    save_csv,
    print_summary,
)
from compare_snapshots import (
    load_csv,
    save_no_shows,
    print_report,
)
from nfl_run_game import evaluate_snapshot_quality, MIN_HALFTIME_RATIO
from telegram_notify import send_telegram


# ── Timing config ──────────────────────────────────────────────────────────────
PRE_GAME_OFFSET_MIN   = 60   # scrape this many minutes BEFORE tip-off
# Refuse a "pre-game" baseline this close to tip-off, same as NFL: a late
# baseline compared against the second snapshot fabricates no-shows.
MIN_PREGAME_LEAD_MIN  = 20
# The second snapshot moved earlier on 2026-12-07 (was Q2 <=2 min / 52 min,
# Warriors 80 min). NFL showed TM's resale marketplace thins out as a game
# goes on (CLAUDE.md 4.2), so we take it around the middle of Q2 instead of
# right at the buzzer. Q2 <=6 min is ~40 min after tip-off.
HALFTIME_FALLBACK_MIN = 40   # fallback offset AFTER tip-off if live clock unavailable
POLL_INTERVAL_SEC     = 30   # how often to check the live game clock
Q2_TRIGGER_MIN        = 6    # trigger halftime scrape when Q2 clock ≤ this many minutes
Q2_REFRESH_MIN        = 9    # re-navigate event URL to refresh endpoints when Q2 clock ≤ this many minutes

# The founder only wants Telegram outcomes for these teams' games.
NBA_TELEGRAM_TEAMS = {"warriors"}
WARM_INTERVAL_MIN     = 25   # how often to refresh TM page during keep-alive wait

# Teams that keep the browser open between pre-game and halftime to avoid bot detection
KEEP_ALIVE_TEAMS = {"warriors"}


def get_tipoff_utc(event: dict) -> datetime:
    dt_str = event.get("dates", {}).get("start", {}).get("dateTime")
    if not dt_str:
        raise RuntimeError("Event has no dateTime field — cannot schedule automatically.")
    return datetime.fromisoformat(dt_str.replace("Z", "+00:00"))


def sleep_until(target: datetime, label: str) -> None:
    now  = datetime.now(timezone.utc)
    wait = (target - now).total_seconds()
    if wait <= 0:
        print(f"  [{label}] Scheduled time already passed — running now.")
        return
    wake = target.strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"  Waiting until {wake} for {label} scrape ({wait / 60:.1f} min from now)...")
    time.sleep(wait)


def parse_clock_minutes(clock_str: str) -> float:
    """Parse NBA live clock 'PT02M34.56S' → total minutes as float."""
    match = re.match(r"PT(\d+)M([\d.]+)S", clock_str or "")
    if not match:
        return 99.0
    return int(match.group(1)) + float(match.group(2)) / 60


def find_team_game(games: list[dict], nba_city: str) -> dict | None:
    """Return the game dict for the given team from a live scoreboard games list."""
    for game in games:
        home = game.get("homeTeam", {}).get("teamCity", "")
        away = game.get("awayTeam", {}).get("teamCity", "")
        if nba_city in home or nba_city in away:
            return game
    return None


def warm_browser(page) -> None:
    """Navigate to the TM homepage to keep the browser session alive without hammering the event URL."""
    print(f"  [keep-alive] Warming session via TM homepage...")
    try:
        page.goto("https://www.ticketmaster.com", wait_until="load", timeout=45000)
        page.wait_for_timeout(5000)
    except Exception as e:
        print(f"  [keep-alive] Warning: warm refresh failed: {e}")


def wait_for_halftime(tipoff: datetime, nba_city: str, warm_page=None, fallback_min: int = HALFTIME_FALLBACK_MIN,
                      event_url: str | None = None, endpoints_path: str | None = None) -> None:
    """
    Poll NBA live scoreboard every 30s and return when Q2 has ≤2 min left.
    Falls back to a fixed offset if nba_api is unavailable or game not found.

    If event_url and endpoints_path are provided (keep-alive teams), re-navigates
    the event URL at Q2 ≤Q2_REFRESH_MIN to capture fresh endpoints before halftime.
    """
    try:
        from nba_api.live.nba.endpoints import scoreboard as nba_scoreboard
        live_available = True
    except ImportError:
        live_available = False

    fallback_time = tipoff + timedelta(minutes=fallback_min)

    if not live_available:
        print(f"  nba_api not installed — using fixed {fallback_min}min fallback.")
        sleep_until(fallback_time, "halftime")
        return

    print(f"  Polling live game clock every {POLL_INTERVAL_SEC}s "
          f"(fallback at {fallback_time.strftime('%H:%M UTC')})...")

    last_warm = datetime.now(timezone.utc)
    endpoints_refreshed = False

    while True:
        elapsed = (datetime.now(timezone.utc) - tipoff).total_seconds() / 60
        if elapsed < 20:
            time.sleep(60)
            continue

        if datetime.now(timezone.utc) >= fallback_time:
            print("  Fallback deadline reached — triggering halftime scrape.")
            return

        # Periodically refresh TM homepage to keep browser session warm
        if warm_page:
            since_warm = (datetime.now(timezone.utc) - last_warm).total_seconds() / 60
            if since_warm >= WARM_INTERVAL_MIN:
                warm_browser(warm_page)
                last_warm = datetime.now(timezone.utc)

        try:
            board = nba_scoreboard.ScoreBoard()
            game  = find_team_game(board.games.get_dict(), nba_city)

            if game:
                period = game.get("period", 0)
                clock  = game.get("gameClock", "")
                status = game.get("gameStatusText", "")
                mins   = parse_clock_minutes(clock)
                print(f"  Live: Q{period} | {clock} | {status}")

                # Re-navigate event URL to capture fresh endpoints a few min before halftime
                if period == 2 and mins <= Q2_REFRESH_MIN and not endpoints_refreshed \
                        and warm_page and event_url and endpoints_path:
                    print(f"  Q2 ≤{Q2_REFRESH_MIN} min — refreshing TM endpoints for halftime scrape...")
                    ok = refresh_endpoints(warm_page, event_url, endpoints_path)
                    if ok:
                        print("  Endpoints refreshed successfully.")
                    else:
                        print("  Warning: endpoint refresh failed — will fall back to full page load at halftime.")
                    endpoints_refreshed = True

                if period == 2 and mins <= Q2_TRIGGER_MIN:
                    print(f"  Q2 has ≤{Q2_TRIGGER_MIN} min left — triggering halftime scrape!")
                    return
            else:
                print(f"  {nba_city} game not yet in live scoreboard — waiting...")

        except Exception as e:
            print(f"  Live poll error: {e}")

        time.sleep(POLL_INTERVAL_SEC)


def notify_scrape_status(team_slug: str, message: str) -> None:
    """One Telegram outcome message per game, only for NBA_TELEGRAM_TEAMS."""
    if team_slug in NBA_TELEGRAM_TEAMS:
        send_telegram(message)


def get_opponent_record(opponent_name: str) -> dict:
    """
    Look up opponent's current win/loss record from NBA live standings.
    Returns {wins, losses, win_pct} or empty dict if unavailable.
    """
    try:
        from nba_api.stats.endpoints import leaguestandings
        df = leaguestandings.LeagueStandings().get_data_frames()[0]
        # Match on TeamCity + TeamName (e.g. "Phoenix" + "Suns" → "Phoenix Suns")
        df["FullName"] = df["TeamCity"] + " " + df["TeamName"]
        match = df[df["FullName"].str.lower() == opponent_name.lower()]
        if match.empty and opponent_name.strip():
            # Try partial match on last word (team nickname)
            nickname = opponent_name.split()[-1].lower()
            match = df[df["TeamName"].str.lower() == nickname]
        if not match.empty:
            row = match.iloc[0]
            wins   = int(row.get("WINS", row.get("W", 0)))
            losses = int(row.get("LOSSES", row.get("L", 0)))
            total  = wins + losses
            return {
                "opponent_wins":    wins,
                "opponent_losses":  losses,
                "opponent_win_pct": round(wins / total, 3) if total else 0.0,
            }
    except Exception:
        pass
    return {}


def save_game_meta(event: dict, team: dict, gdir: str) -> None:
    """Save game_meta.json with contextual data for model/dashboard use."""
    path = os.path.join(gdir, "game_meta.json")
    if os.path.isfile(path):
        return  # already saved

    name    = event.get("name", "")
    game_dt = event.get("dates", {}).get("start", {}).get("localDate", "")
    local_t = event.get("dates", {}).get("start", {}).get("localTime", "")
    arena   = event.get("_embedded", {}).get("venues", [{}])[0].get("name", "")
    city    = event.get("_embedded", {}).get("venues", [{}])[0].get("city", {}).get("name", "")

    # Extract opponent from event name
    # Strip playoff prefix up to first colon (e.g. "East Conf Qtrs: ...")
    clean_name = re.sub(r'^[^:]+:\s*', '', name).strip() if ':' in name else name

    opponent = ""
    for sep in (" vs. ", " v. ", " vs ", " v "):
        for src in (name, clean_name):
            if sep in src:
                part = src.split(sep, 1)[1].strip()
                # Strip trailing playoff junk ("Rd 1 Hm Gm 2", "HM GM2", etc.)
                part = re.split(r'\s+(?:Rd\s*\d|Hm\s+Gm|HM\s+GM)\b', part, flags=re.IGNORECASE)[0].strip()
                opponent = part
                break
        if opponent:
            break

    # Playoff "Away at Home" format — opponent is the away team (before " at ")
    if not opponent and " at " in clean_name:
        away = clean_name.split(" at ")[0].strip()
        away = re.split(r'\s+(?:Rd\s*\d|Hm\s+Gm|HM\s+GM)\b', away, flags=re.IGNORECASE)[0].strip()
        if away:
            opponent = away

    # Fallback: parse opponent slug from folder name (e.g. "2026-04-07_dallas_mavericks_at_clippers")
    if not opponent:
        folder_base = os.path.basename(gdir)
        if "_at_" in folder_base:
            opp_slug_guess = folder_base.split("_at_")[0].split("_", 1)[1]  # e.g. "dallas_mavericks"
            # Convert slug to full name via TEAMS
            for slug, cfg in TEAMS.items():
                if slug == opp_slug_guess.split("_")[-1] or cfg["tm_keyword"].lower().replace(" ", "_") == opp_slug_guess:
                    opponent = cfg["tm_keyword"]
                    break

    # Day of week from game date
    day_of_week = ""
    if game_dt:
        try:
            day_of_week = datetime.strptime(game_dt, "%Y-%m-%d").strftime("%A")
        except ValueError:
            pass

    opp_record = get_opponent_record(opponent)
    opp_win_pct = opp_record.get("opponent_win_pct", 0.5)

    # Draw scores
    opp_slug        = slug_from_fullname(opponent)
    home_draw       = team_draw_score(team["slug"])
    opponent_draw   = team_draw_score(opp_slug, opp_win_pct) if opp_slug else round(opp_win_pct * 10 * 0.2 + 5 * 0.8, 2)
    game_appeal     = round((home_draw + opponent_draw) / 2, 2)

    meta = {
        "home_team":       team["slug"],
        "opponent":        opponent,
        "game_date":       game_dt,
        "day_of_week":     day_of_week,
        "tipoff_local":    local_t[:5] if local_t else "",
        "arena":           arena,
        "city":            city,
        "home_draw_score":     home_draw,
        "opponent_draw_score": opponent_draw,
        "game_appeal_score":   game_appeal,
    }
    meta.update(opp_record)

    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"  Game meta saved → {path}")


def run_snapshot(event: dict, url: str, snapshot: str, out_csv: str, max_retries: int = 1, team_slug: str = "default", session=None, save_endpoints_path: str | None = None) -> list[dict]:
    if os.path.isfile(out_csv):
        print(f"\n  [{snapshot}] Already exists — skipping scrape. Loading {out_csv}")
        return load_csv(out_csv)
    scraped_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"\n[{scraped_at}] Starting {snapshot} scrape...")
    facets, offer_price_map, places_facets, embedded_offers = scrape_listings(url, max_retries=max_retries, team_slug=team_slug, session=session, save_endpoints_path=save_endpoints_path)
    if embedded_offers:
        rows = build_rows_from_embedded_offers(embedded_offers, scraped_at)
    elif places_facets:
        rows = parse_seats(facets, places_facets, offer_price_map, scraped_at)
    else:
        rows = []
        for f in facets:
            rows.extend(parse_facet(f, offer_price_map, scraped_at))
    save_csv(rows, out_csv)
    print_summary(event, rows, out_csv)
    return rows


def main():
    load_dotenv()

    # Prevent Mac from sleeping while this runner is active (no-op on Linux/Railway).
    _caffeinate = subprocess.Popen(["caffeinate", "-di"]) if sys.platform == "darwin" else None

    if len(sys.argv) not in (2, 3):
        print("Usage: python run_game.py <team_slug> [YYYY-MM-DD]")
        print("  e.g. python run_game.py warriors 2026-03-11")
        sys.exit(1)

    team      = get_team(sys.argv[1])
    game_date = sys.argv[2] if len(sys.argv) == 3 else None

    max_retries = 4 if team["slug"] in KEEP_ALIVE_TEAMS else 1
    keep_alive  = team["slug"] in KEEP_ALIVE_TEAMS

    print(f"Looking up {team['slug'].title()} home game{' on ' + game_date if game_date else ''} (1 API call)...")
    event   = find_next_home_game(team["tm_keyword"], game_date)
    name    = event.get("name", "Game")
    game_dt = event.get("dates", {}).get("start", {}).get("localDate", "?")
    url     = event.get("url")
    # Some teams (e.g. Wizards) have a non-TM URL in the API — build TM URL from event ID instead
    if not url or "ticketmaster.com" not in url:
        event_id = event.get("id")
        if not event_id:
            raise RuntimeError("Event has no URL or ID in TM API response.")
        url = f"https://www.ticketmaster.com/event/{event_id}"
        print(f"  Non-TM URL detected — using: {url}")

    gdir    = game_dir(team["slug"], game_dt, name)
    pg_csv  = pre_game_csv(gdir)
    ht_csv  = halftime_csv(gdir)
    noshows = no_shows_csv(gdir)
    os.makedirs(gdir, exist_ok=True)
    save_game_meta(event, team, gdir)

    # Upsert game to Supabase and keep the id for linking listings/no-shows
    import json as _json
    _meta_path = os.path.join(gdir, "game_meta.json")
    _meta = _json.load(open(_meta_path)) if os.path.isfile(_meta_path) else {}
    _game_id = supabase_client.upsert_game(_meta, league="nba")

    tipoff        = get_tipoff_utc(event)
    pre_game_time = tipoff - timedelta(minutes=PRE_GAME_OFFSET_MIN)

    print(f"\n  Game:             {name}  ({game_dt})")
    print(f"  Tip-off:          {tipoff.strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"  Pre-game scrape:  {pre_game_time.strftime('%H:%M UTC')}  ({PRE_GAME_OFFSET_MIN} min before tip-off)")
    ht_fallback_min = team.get("halftime_fallback_min", HALFTIME_FALLBACK_MIN)
    print(f"  Halftime scrape:  Live clock (Q2 ≤{Q2_TRIGGER_MIN} min)  |  fallback: {ht_fallback_min} min after tip-off")
    if keep_alive:
        print(f"  Keep-alive:       Browser stays open, refreshes TM every {WARM_INTERVAL_MIN} min")
    print(f"  Data folder:      {gdir}/")
    print()

    endpoints_path = os.path.join(gdir, "endpoints.json")
    browser_session = None
    game_label = f"{team['slug'].title()} vs {_meta.get('opponent') or name} ({game_dt})"
    try:
        # ── Snapshot 1: pre-game ───────────────────────────────────────────────
        sleep_until(pre_game_time, "pre_game")
        lead_s = (tipoff - datetime.now(timezone.utc)).total_seconds() - MIN_PREGAME_LEAD_MIN * 60
        if lead_s <= 0 and not os.path.isfile(pg_csv):
            mins_late = (datetime.now(timezone.utc) - pre_game_time).total_seconds() / 60
            msg = (f"{game_label}: NOT scraped. The runner started {mins_late:.0f} min after the "
                   f"pre-game window (tip-off {tipoff.strftime('%H:%M UTC')}), too late for a "
                   f"real baseline. Nothing recorded.")
            print(f"  {msg}")
            notify_scrape_status(team["slug"], f"❌ {msg}")
            return
        # Jitter 0–4 min so simultaneous runners don't all hit TM at once,
        # never pushing the scrape inside MIN_PREGAME_LEAD_MIN.
        jitter = random.randint(0, max(0, min(240, int(lead_s))))
        if jitter:
            print(f"  [jitter] Waiting {jitter}s before scrape to avoid simultaneous requests...")
            time.sleep(jitter)
        if keep_alive:
            print("  [keep-alive] Launching persistent browser session...")
            browser_session = launch_browser_session(team["slug"])
        # For keep-alive teams, save XHR endpoints during pre-game for reuse at halftime
        try:
            pre_rows = run_snapshot(
                event, url, "pre_game", pg_csv,
                max_retries=max_retries, team_slug=team["slug"], session=browser_session,
                save_endpoints_path=endpoints_path if keep_alive else None,
            )
        except Exception as e:
            notify_scrape_status(team["slug"], f"❌ {game_label}: NOT scraped. Pre-game scrape failed: {e}")
            raise
        supabase_client.insert_listings(_game_id, pre_rows, "pre_game", team["slug"], game_dt)

        # ── Snapshot 2: halftime (live clock) ─────────────────────────────────
        print("\nWaiting for halftime...")
        warm_page = browser_session[2] if browser_session else None  # page object
        wait_for_halftime(
            tipoff, team["nba_city"],
            warm_page=warm_page,
            fallback_min=team.get("halftime_fallback_min", HALFTIME_FALLBACK_MIN),
            event_url=url if keep_alive else None,
            endpoints_path=endpoints_path if keep_alive else None,
        )

        # For keep-alive teams, use saved endpoints to avoid re-loading the event URL
        if keep_alive and browser_session and os.path.isfile(endpoints_path):
            print(f"\n  [keep-alive] Attempting halftime scrape via saved endpoints (no page navigation)...")
            if os.path.isfile(ht_csv):
                print(f"  [halftime] Already exists — skipping scrape. Loading {ht_csv}")
                ht_rows = load_csv(ht_csv)
            else:
                try:
                    scraped_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    print(f"\n[{scraped_at}] Starting halftime scrape...")
                    page = browser_session[2]
                    facets, offer_price_map, places_facets, embedded_offers = scrape_from_endpoints(page, endpoints_path, scraped_at)
                    if embedded_offers:
                        ht_rows = build_rows_from_embedded_offers(embedded_offers, scraped_at)
                    elif places_facets:
                        ht_rows = parse_seats(facets, places_facets, offer_price_map, scraped_at)
                    else:
                        ht_rows = []
                        for f in facets:
                            ht_rows.extend(parse_facet(f, offer_price_map, scraped_at))
                    if not ht_rows:
                        raise RuntimeError("Direct endpoint returned 0 seats — endpoints likely expired.")
                    save_csv(ht_rows, ht_csv)
                    print_summary(event, ht_rows, ht_csv)
                except Exception as e:
                    print(f"  [keep-alive] Direct endpoint scrape failed ({e}) — falling back to full page load.")
                    ht_rows = run_snapshot(event, url, "halftime", ht_csv, max_retries=max_retries, team_slug=team["slug"], session=browser_session)
        else:
            try:
                ht_rows = run_snapshot(event, url, "halftime", ht_csv, max_retries=max_retries, team_slug=team["slug"], session=browser_session)
            except Exception as e:
                notify_scrape_status(team["slug"], f"❌ {game_label}: NOT scraped. Halftime scrape failed: {e}")
                raise

        supabase_client.insert_listings(_game_id, ht_rows, "halftime", team["slug"], game_dt)

        # ── Compare (same trust gates as NFL, see evaluate_snapshot_quality) ──
        print("\nComparing snapshots...")
        pre_rows = load_csv(pg_csv) if os.path.isfile(pg_csv) else []
        ht_rows  = load_csv(ht_csv) if os.path.isfile(ht_csv) else []
        evaluation = evaluate_snapshot_quality(pre_rows, ht_rows)

        if evaluation.verdict == "no_pregame":
            notify_scrape_status(team["slug"], f"❌ {game_label}: NOT scraped. Pre-game scrape found 0 "
                                               f"listings (page off-sale or blocked). Nothing recorded.")
            return
        if evaluation.verdict == "marketplace_collapsed":
            msg = (f"Halftime listings collapsed to {len(ht_rows)} from {len(pre_rows)} pre-game "
                   f"(below {MIN_HALFTIME_RATIO:.0%}), likely TM closing out listings, not real "
                   f"no-shows. Skipping no-show insert.")
            print(f"  {msg}")
            notify_scrape_status(team["slug"], f"⚠️ {game_label}: scraped but no-shows NOT recorded. {msg}")
            return
        no_shows = evaluation.no_shows
        if evaluation.verdict == "impossible_no_shows":
            msg = (f"{len(no_shows)} no-shows exceeds the smaller snapshot (pre-game {len(pre_rows)}, "
                   f"halftime {len(ht_rows)}), almost certainly mismatched snapshots. Skipping insert.")
            print(f"  {msg}")
            notify_scrape_status(team["slug"], f"⚠️ {game_label}: scraped but no-shows NOT recorded. {msg}")
            return

        save_no_shows(no_shows, noshows)
        supabase_client.insert_no_shows(_game_id, no_shows, team["slug"], game_dt)
        print_report(pre_rows, ht_rows, no_shows, noshows)
        notify_scrape_status(team["slug"], f"✅ {game_label}: scraped. {len(pre_rows):,} seats listed "
                                           f"pre-game, {len(ht_rows):,} at halftime, "
                                           f"{len(no_shows):,} no-shows recorded.")

    except Exception as e:
        # Clean up folder if no CSV data was saved
        if os.path.isdir(gdir):
            files = [f for f in os.listdir(gdir) if f.endswith(".csv")]
            if not files:
                shutil.rmtree(gdir, ignore_errors=True)
        if "No inventory request captured" in str(e):
            print(f"\n  BOT DETECTION — TM blocked the scrape.")
            if _caffeinate:
                _caffeinate.terminate()
            sys.exit(2)
        raise
    finally:
        if browser_session:
            close_browser_session(browser_session[0], browser_session[1])
        if _caffeinate:
            _caffeinate.terminate()


if __name__ == "__main__":
    main()
