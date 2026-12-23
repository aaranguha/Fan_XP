"""
daily_runner.py

Checks today's NBA schedule and launches run_game.py for each team
with a home game today. All teams run in parallel as background processes,
each sleeping until their own game's pre_game and halftime windows.

Logs for each team are written to data/games/nba/<team>/game.log.

Usage:
    python daily_runner.py

Cron setup (runs at 6 AM local time every day):
    crontab -e
    Add this line (update path as needed):
    0 6 * * * cd "/Users/aguha2021/Desktop/CS_Projects/Fan XP" && /opt/homebrew/Caskroom/miniconda/base/bin/python3 daily_runner.py >> data/daily_runner.log 2>&1
"""

import paths

import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

from zoneinfo import ZoneInfo

import requests
from teams import TEAMS, data_dir

PYTHON = sys.executable
EASTERN = ZoneInfo("America/New_York")

# Teams to scrape. Restarted 2026-12-07 with just two teams (Hawks for the
# Atlanta/CREATE-X pilot pitch, Warriors locally) to keep TM traffic low next
# to the NFL runner on the same Mac. Override with NBA_TEAMS="a,b,c" or "all".
DEFAULT_NBA_TEAMS = "hawks,warriors"

# Same reasoning as nfl_runner.SCHEDULE_RETRY_MAX_S: one network blip on the
# schedule lookup must not lose the whole day.
SCHEDULE_RETRY_MAX_S = 30 * 60

# NBA team tricode → our slug (stable across seasons)
NBA_TRICODE_TO_SLUG = {
    "ATL": "hawks",       "BOS": "celtics",      "BKN": "nets",
    "CHA": "hornets",     "CHI": "bulls",        "CLE": "cavaliers",
    "DAL": "mavericks",   "DEN": "nuggets",      "DET": "pistons",
    "GSW": "warriors",    "HOU": "rockets",      "IND": "pacers",
    "LAC": "clippers",    "LAL": "lakers",       "MEM": "grizzlies",
    "MIA": "heat",        "MIL": "bucks",        "MIN": "timberwolves",
    "NOP": "pelicans",    "NYK": "knicks",       "OKC": "thunder",
    "ORL": "magic",       "PHI": "76ers",        "PHX": "suns",
    "POR": "blazers",     "SAC": "kings",        "SAS": "spurs",
    "TOR": "raptors",     "UTA": "jazz",         "WAS": "wizards",
    # ESPN's abbreviations for the teams where they differ from the NBA's.
    # ESPN is the first schedule source, so without these every Warriors home
    # game was silently skipped (ESPN says "GS", found 2026-12-07).
    "GS":  "warriors",    "NY":  "knicks",       "SA":  "spurs",
    "NO":  "pelicans",    "UTAH": "jazz",        "WSH": "wizards",
}


def get_home_teams_espn(today: str) -> list[str]:
    """Fetch today's home teams from ESPN scoreboard API."""
    date_str = today.replace("-", "")  # YYYYMMDD
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={date_str}"
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    resp.raise_for_status()

    slugs = []
    for event in resp.json().get("events", []):
        comps = event["competitions"][0]
        home = next((t for t in comps["competitors"] if t["homeAway"] == "home"), None)
        away = next((t for t in comps["competitors"] if t["homeAway"] == "away"), None)
        if not home:
            continue
        tricode = home["team"]["abbreviation"]
        slug = NBA_TRICODE_TO_SLUG.get(tricode)
        if slug:
            home_name = home["team"]["displayName"]
            away_name = away["team"]["displayName"] if away else "?"
            print(f"  Home game found: {away_name} at {home_name}  →  slug: {slug}")
            slugs.append(slug)
    return slugs


def get_home_teams_nba_cdn(today: str) -> list[str]:
    """Fetch today's home teams from NBA CDN schedule (fallback)."""
    url = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2_1.json"
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    resp.raise_for_status()

    date_prefix = datetime.strptime(today, "%Y-%m-%d").strftime("%m/%d/%Y")
    game_dates  = resp.json()["leagueSchedule"]["gameDates"]

    slugs = []
    for gd in game_dates:
        if not gd["gameDate"].startswith(date_prefix):
            continue
        for game in gd["games"]:
            tricode = game.get("homeTeam", {}).get("teamTricode", "")
            slug    = NBA_TRICODE_TO_SLUG.get(tricode)
            if slug:
                home_city = game["homeTeam"]["teamCity"]
                away_city = game["awayTeam"]["teamCity"]
                print(f"  Home game found: {home_city} vs {away_city}  →  slug: {slug}")
                slugs.append(slug)
        break
    return slugs


def get_home_teams_today(today: str) -> list[str]:
    """Return slugs for all teams with a home game today. Tries ESPN first, NBA CDN as fallback."""
    try:
        slugs = get_home_teams_espn(today)
        print(f"  (schedule source: ESPN)")
        return slugs
    except Exception as e:
        print(f"  ESPN schedule failed ({e}), trying NBA CDN...")

    slugs = get_home_teams_nba_cdn(today)
    print(f"  (schedule source: NBA CDN)")
    return slugs


def get_home_teams_with_retry(today: str, sleep=time.sleep) -> list[str]:
    """get_home_teams_today(), retrying network errors with backoff (30s
    doubling to 5 min) for up to SCHEDULE_RETRY_MAX_S."""
    waited, delay = 0, 30
    while True:
        try:
            return get_home_teams_today(today)
        except requests.RequestException as e:
            if waited + delay > SCHEDULE_RETRY_MAX_S:
                raise
            print(f"  Schedule fetch failed: {e}. Retrying in {delay}s...")
            sleep(delay)
            waited += delay
            delay = min(delay * 2, 300)


def allowed_teams(slugs: list[str], setting: str | None = None) -> list[str]:
    """Keep only the teams in NBA_TEAMS ("all" keeps everything)."""
    setting = (setting if setting is not None else os.getenv("NBA_TEAMS", DEFAULT_NBA_TEAMS)).strip().lower()
    if setting == "all":
        return slugs
    allowed = {t.strip() for t in setting.split(",") if t.strip()}
    return [s for s in slugs if s in allowed]


def launch_team(slug: str, today: str) -> subprocess.Popen:
    """
    Launch run_game.py for a team as a background process.
    Stdout and stderr are appended to data/games/nba/<slug>/game.log.
    """
    log_dir  = data_dir(slug)
    os.makedirs(log_dir, exist_ok=True)
    log_path = f"{log_dir}/game.log"

    log_file = open(log_path, "a")
    log_file.write(f"\n{'='*54}\n")
    log_file.write(f"  Run started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    log_file.write(f"{'='*54}\n")
    log_file.flush()

    proc = subprocess.Popen(
        [PYTHON, "run_game.py", slug, today],
        stdout=log_file,
        stderr=log_file,
    )
    return proc, log_file


def print_log_tail(slug: str, lines: int = 40) -> None:
    """Copy the end of a failed team's game.log into this job's own output.
    The cleanup below can delete a team's folder (log included) when a game
    captured nothing, and checkout cleans the workspace on the next run:
    on 2026-12-08/10 both NBA games failed and the reason was lost."""
    path = f"{data_dir(slug)}/game.log"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            tail = f.readlines()[-lines:]
    except OSError:
        print(f"  [{slug}] (no game.log to show)")
        return
    print(f"  ---- last {len(tail)} lines of {path} ----")
    for line in tail:
        print(f"  | {line.rstrip()}")
    print("  ---- end of log ----")


def main():
    # NBA_GAME_DATE lets a manual dispatch target a specific day; otherwise
    # "today" is the Eastern date (the 1:30 AM ET trigger is still the
    # previous evening on the Pacific-time runner Mac).
    today = os.getenv("NBA_GAME_DATE", "").strip() or datetime.now(EASTERN).strftime("%Y-%m-%d")
    print(f"[{today}] Checking today's NBA schedule...")

    try:
        slugs = get_home_teams_with_retry(today)
    except Exception as e:
        print(f"Error fetching schedule: {e}")
        sys.exit(1)

    all_slugs = slugs
    slugs = allowed_teams(slugs)
    if all_slugs and not slugs:
        print(f"No home games today for the teams we track ({os.getenv('NBA_TEAMS', DEFAULT_NBA_TEAMS)}).")
        return
    if not slugs:
        print("No home games today.")
        return

    # Priority teams launch first
    PRIORITY = ["warriors"]
    slugs = sorted(slugs, key=lambda s: (0 if s in PRIORITY else 1, s))

    print(f"\nLaunching {len(slugs)} game runner(s)...\n")

    procs = []
    for i, slug in enumerate(slugs):
        if i > 0:
            time.sleep(5)   # stagger launches to avoid TM API rate limit (429)
        proc, log_file = launch_team(slug, today)
        procs.append((slug, proc, log_file))
        print(f"  [{slug}] PID {proc.pid}  →  {data_dir(slug)}/game.log")

    print(f"\nAll {len(procs)} runner(s) started. Waiting for games to complete...")
    print("(Each runner sleeps until its own game time — this may take many hours)\n")

    succeeded, failed = [], []
    for slug, proc, log_file in procs:
        proc.wait()
        log_file.close()
        if proc.returncode == 0:
            status = "done"
            succeeded.append(slug)
        elif proc.returncode == 2:
            status = "FAILED (Bot Detection)"
            failed.append(slug)
        else:
            status = f"FAILED (exit {proc.returncode})"
            failed.append(slug)
        print(f"  [{slug}] {status}")
        if proc.returncode != 0:
            print_log_tail(slug)

    # Remove empty game folders, then empty team folders. Scoped to NBA games
    # only: before the 2026-12-22 restructure this walked all of data/ and
    # would have deleted NFL team folders (data/nfl/<team>) as "empty games".
    nba_games = paths.games_dir("nba")
    for team_dir in (os.listdir(nba_games) if os.path.isdir(nba_games) else []):
        team_path = os.path.join(nba_games, team_dir)
        if not os.path.isdir(team_path):
            continue
        for game_folder in os.listdir(team_path):
            game_path = os.path.join(team_path, game_folder)
            if not os.path.isdir(game_path):
                continue
            csvs = [f for f in os.listdir(game_path) if f.endswith(".csv")]
            if not csvs:
                print(f"  Removing empty folder: {game_path}")
                shutil.rmtree(game_path, ignore_errors=True)
        # Remove team folder if it has no game data at all
        remaining = [f for f in os.listdir(team_path) if f != "game.log"]
        if not remaining:
            print(f"  Removing empty team folder: {team_path}")
            shutil.rmtree(team_path, ignore_errors=True)

    # Regenerate HTML for teams that completed successfully, then push to Vercel
    if succeeded:
        print(f"\nRegenerating HTML for: {', '.join(succeeded)}")
        for slug in succeeded:
            result = subprocess.run(
                [PYTHON, "generate_team_story.py", slug],
                capture_output=True, text=True
            )
            if result.returncode == 0:
                print(f"  [{slug}] HTML regenerated")
            else:
                print(f"  [{slug}] HTML generation failed:\n{result.stderr.strip()}")

        print("\nCommitting and pushing to GitHub (triggers Vercel deploy)...")
        date_str = today
        teams_str = ", ".join(succeeded)

        # On Railway, configure git credentials from environment variables
        github_token = os.getenv("GITHUB_TOKEN", "").strip()
        if github_token:
            git_email = os.getenv("GIT_USER_EMAIL", "bot@fanxp.com")
            git_name  = os.getenv("GIT_USER_NAME", "FanXP Bot")
            subprocess.run(["git", "config", "user.email", git_email], check=True)
            subprocess.run(["git", "config", "user.name",  git_name],  check=True)
            raw_url = subprocess.check_output(["git", "remote", "get-url", "origin"]).decode().strip()
            if "github.com" in raw_url and f"{github_token}@" not in raw_url:
                # Normalize to https://token@github.com/user/repo.git
                if raw_url.startswith("git@github.com:"):
                    path = raw_url.replace("git@github.com:", "").rstrip(".git")
                else:
                    path = raw_url.split("github.com/", 1)[-1].rstrip(".git")
                auth_url = f"https://{github_token}@github.com/{path}.git"
                subprocess.run(["git", "remote", "set-url", "origin", auth_url], check=True)

        subprocess.run(["git", "add", str(paths.DATA), str(paths.SITE)], check=True)
        subprocess.run([
            "git", "commit", "-m",
            # "NBA auto-update" (like "NFL auto-update") marks a data commit
            # the deploy guard must never revert.
            f"NBA auto-update {date_str}: {teams_str}"
        ], check=True)
        result = subprocess.run(["git", "push"])
        if result.returncode == 0:
            print("  Pushed — Vercel will deploy automatically.")
        else:
            print("  git push failed — check SSH keys / remote access.")

    print("\nAll done. Results are under data/games/nba/<team>/.")
    # A failed game must turn the job red, or nobody notices (the 12/08 and
    # 12/10 NBA games both failed under a green "success" run).
    if failed:
        print(f"\nFailed: {', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
