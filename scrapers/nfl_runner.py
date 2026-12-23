"""
nfl_runner.py

Checks today's NFL schedule and launches nfl_run_game.py for each team
with a home game today. Mirrors daily_runner.py for NBA.

NFL season runs September–February.
Games are played Thursday nights, Sunday afternoons/nights, Monday nights.

Usage:
    python nfl_runner.py

Cron (via GitHub Actions — see .github/workflows/nfl.yml):
    Sundays    17:00 UTC (noon ET)
    Mondays    23:00 UTC (6 PM ET)
    Thursdays  23:00 UTC (6 PM ET)
"""

import paths

import os
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from nfl_teams import NFL_TEAMS
from cfb_events import events_on as cfb_events_on

load_dotenv()

EASTERN = ZoneInfo("America/New_York")

PYTHON = sys.executable

# TM lists plenty of non-game NFL inventory (open practices, hospitality
# add-ons) that still matches classificationName=Football on game day —
# filter those out by name.
TM_NOISE_TERMS = ("training camp", "not a game ticket", "club pass", "hotel package", "parking", "suite")


def get_home_teams_tm(today: str) -> list[str]:
    """
    Find today's NFL home games via the Ticketmaster Discovery API instead of
    ESPN's scoreboard — ESPN's CDN blocks GitHub Actions' hosted-runner IP
    ranges (confirmed 403 on a live run), while TM's API is already core to
    the scraping pipeline and reachable from the same runners.

    One query for all of today's Football events (TM has no per-team bulk
    schedule endpoint, but classification+date covers every team at once).
    TM lists the home team first, but preseason events are often prefixed
    ("Preseason Game 1: Pittsburgh Steelers v Green Bay Packers"), so we take
    the *leftmost* team name found in the event name rather than assuming it
    starts the string — and require a second team name elsewhere in the name
    too, so a bare listing like "New York Jets" (no opponent) doesn't match.
    """
    tm_api_key = os.getenv("TICKETMASTER_API_KEY", "").strip()
    if not tm_api_key:
        raise RuntimeError("TICKETMASTER_API_KEY not set in .env")

    resp = requests.get(
        "https://app.ticketmaster.com/discovery/v2/events.json",
        params={
            "apikey":             tm_api_key,
            "classificationName": "Football",
            "countryCode":        "US",
            "localStartDateTime": f"{today}T00:00:00,{today}T23:59:59",
            "sort":               "date,asc",
            "size":               50,
        },
        timeout=15,
    )
    resp.raise_for_status()
    events = resp.json().get("_embedded", {}).get("events", [])

    slugs = []
    for event in events:
        name = event.get("name", "")
        name_lower = name.lower()
        if any(term in name_lower for term in TM_NOISE_TERMS):
            continue

        matches = []  # (index, slug)
        for slug, team in NFL_TEAMS.items():
            idx = name_lower.find(team["tm_keyword"].lower())
            if idx >= 0:
                matches.append((idx, slug))
        if len(matches) < 2:
            continue  # only one (or zero) team mentioned — not a real matchup

        matches.sort()
        home_slug = matches[0][1]
        print(f"  Home game: {name}  →  slug: {home_slug}")
        slugs.append(home_slug)

    # TM can list the same game as more than one matching event (e.g. a
    # separate resale/VIP-package listing alongside the base event, both
    # mentioning both team names). A team can only host one home game per
    # day, so a repeated slug means one game got counted twice -- confirmed
    # live 2026-09-20/21 (runs 35531541265/35549121946): "broncos" was
    # returned twice, launching two subprocesses that raced on the same
    # game.log/pre_game.csv/.scrape_complete files (interleaved, corrupted
    # log output; a redundant duplicate scrape of the same event). De-dupe
    # while preserving first-seen order.
    seen = set()
    deduped = []
    for slug in slugs:
        if slug not in seen:
            seen.add(slug)
            deduped.append(slug)
    return deduped


def launch_cfb_event(ev_slug: str) -> tuple:
    """College games ride along in the NFL job (both runners are busy all day
    with the NFL and NBA jobs, so a separate job would never get a runner)."""
    log_dir = paths.games_dir("cfb", ev_slug)
    os.makedirs(log_dir, exist_ok=True)
    log_file = open(f"{log_dir}/game.log", "a")
    log_file.write(f"\n{'='*54}\n  Run started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n{'='*54}\n")
    log_file.flush()
    proc = subprocess.Popen([PYTHON, "cfb_run_game.py", ev_slug], stdout=log_file, stderr=log_file)
    return proc, log_file


def launch_team(slug: str, today: str) -> tuple:
    log_dir  = paths.games_dir("nfl", slug)
    os.makedirs(log_dir, exist_ok=True)
    log_path = f"{log_dir}/game.log"

    log_file = open(log_path, "a")
    log_file.write(f"\n{'='*54}\n")
    log_file.write(f"  Run started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    log_file.write(f"{'='*54}\n")
    log_file.flush()

    proc = subprocess.Popen(
        [PYTHON, "nfl_run_game.py", slug, today],
        stdout=log_file,
        stderr=log_file,
    )
    return proc, log_file


# 2026-11-22: one DNS failure on this lookup at 8:30 AM ET killed the whole
# day's job, and 7 of 8 home games lost their pre-game snapshot before anyone
# re-ran it. Network errors are retried for up to SCHEDULE_RETRY_MAX_S, which
# still leaves hours before any 1 PM kickoff's pre-game scrape.
SCHEDULE_RETRY_MAX_S = 30 * 60


def get_home_teams_with_retry(today: str, sleep=time.sleep) -> list[str]:
    """get_home_teams_tm(), retrying network errors with backoff (30s doubling
    to 5 min) for up to SCHEDULE_RETRY_MAX_S. Anything else (e.g. a missing
    API key) raises immediately."""
    waited, delay, attempt = 0, 30, 1
    while True:
        try:
            return get_home_teams_tm(today)
        except requests.RequestException as e:
            if waited + delay > SCHEDULE_RETRY_MAX_S:
                raise
            print(f"  Schedule fetch failed (attempt {attempt}): {e}. Retrying in {delay}s...")
            sleep(delay)
            waited += delay
            delay = min(delay * 2, 300)
            attempt += 1


def main():
    # NFL_GAME_DATE lets a manual dispatch start the night before a game day
    # (see nfl.yml's game_date input) instead of relying on the scheduled
    # trigger, which has fired 2-5h late.
    today = os.getenv("NFL_GAME_DATE", "").strip() or datetime.now(EASTERN).strftime("%Y-%m-%d")
    print(f"[{today}] Checking today's NFL schedule...")

    try:
        slugs = get_home_teams_with_retry(today)
    except Exception as e:
        print(f"Error fetching NFL schedule: {e}")
        sys.exit(1)

    cfb_today = [e["slug"] for e in cfb_events_on(today)]
    if cfb_today:
        print(f"  College games today: {', '.join(cfb_today)}")

    if not slugs and not cfb_today:
        print("No NFL home games today.")
        return

    print(f"\nLaunching {len(slugs) + len(cfb_today)} game runner(s)...\n")

    # (name, proc, log_file, log_path); college names are "cfb:<event>".
    procs = []
    for i, slug in enumerate(slugs):
        if i > 0:
            time.sleep(5)
        proc, log_file = launch_team(slug, today)
        log_path = f"{paths.games_dir('nfl', slug)}/game.log"
        procs.append((slug, proc, log_file, log_path))
        print(f"  [{slug}] PID {proc.pid}  →  {log_path}")
    for ev_slug in cfb_today:
        time.sleep(5)
        proc, log_file = launch_cfb_event(ev_slug)
        log_path = f"{paths.games_dir('cfb', ev_slug)}/game.log"
        procs.append((f"cfb:{ev_slug}", proc, log_file, log_path))
        print(f"  [cfb:{ev_slug}] PID {proc.pid}  →  {log_path}")

    print(f"\nAll {len(procs)} runner(s) started. Waiting for completion...\n")

    succeeded = []
    failed = []
    for slug, proc, log_file, log_path in procs:
        proc.wait()
        log_file.close()
        if proc.returncode == 0:
            succeeded.append(slug)
            print(f"  [{slug}] done")
        elif proc.returncode == 2:
            print(f"  [{slug}] FAILED (Bot Detection)")
            failed.append(slug)
        else:
            print(f"  [{slug}] FAILED (exit {proc.returncode})")
            failed.append(slug)
            try:
                with open(log_path) as f:
                    tail = f.readlines()[-30:]
                print(f"    --- tail of {log_path} ---")
                for line in tail:
                    print(f"    {line.rstrip()}")
                print(f"    --- end tail ---")
            except OSError as e:
                print(f"    (could not read {log_path}: {e})")

    nfl_succeeded = [s for s in succeeded if not s.startswith("cfb:")]
    cfb_succeeded = [s for s in succeeded if s.startswith("cfb:")]

    if cfb_succeeded:
        print("\nRegenerating the college football dashboard...")
        try:
            subprocess.run([PYTHON, "generate_cfb_dashboard.py"], check=True)
            print("  docs/cfb.html regenerated")
        except Exception as e:
            print(f"  college dashboard generation failed: {e}")

    if nfl_succeeded:
        # Regenerate HTML story pages for ALL teams (reads from Supabase, so
        # any team with prior data will also get refreshed pages)
        print("\nRegenerating NFL story pages...")
        all_slugs = list(NFL_TEAMS.keys()) if len(nfl_succeeded) > 1 else nfl_succeeded
        for slug in all_slugs:
            try:
                subprocess.run([PYTHON, "generate_nfl_story.py", slug], check=True)
                print(f"  [{slug}] HTML regenerated")
            except Exception as e:
                print(f"  [{slug}] HTML generation failed: {e}")

        # Refresh the interactive seat map for any team that just ran, so a
        # real no_shows.csv from tonight's game shows up on the live page
        # within minutes instead of waiting on a manual regen. Only teams
        # with captured venue geometry (data/{slug}/seatmap_geo.json) have
        # a seat map to regenerate at all.
        print("\nRegenerating seat maps for tonight's teams...")
        for slug in nfl_succeeded:
            if not os.path.isfile(f"{paths.venue_dir('nfl', slug)}/seatmap_geo.json"):
                print(f"  [{slug}] no captured geometry — skipping seat map")
                continue
            try:
                subprocess.run([PYTHON, "extract_stadium_geo.py", slug], check=True)
                subprocess.run([PYTHON, "build_stadium_seatmap.py", slug], check=True)
                print(f"  [{slug}] seat map regenerated")
            except Exception as e:
                print(f"  [{slug}] seat map regeneration failed: {e}")

    if succeeded:
        print(f"\nCommitting and pushing to GitHub...")
        date_str  = datetime.now().strftime("%Y-%m-%d")
        teams_str = ", ".join(succeeded)

        github_token = os.getenv("GITHUB_TOKEN", "").strip()
        if github_token:
            git_email = os.getenv("GIT_USER_EMAIL", "github-actions[bot]@users.noreply.github.com")
            git_name  = os.getenv("GIT_USER_NAME",  "github-actions[bot]")
            subprocess.run(["git", "config", "user.email", git_email], check=True)
            subprocess.run(["git", "config", "user.name",  git_name],  check=True)

        # "data/" (not just "data/nfl/") so a regenerated seat map's
        # data/{slug}/seatmap_extract.json — which lives outside data/nfl/,
        # alongside the captured venue geometry — gets committed too.
        # All captured data plus the rebuilt site (geometry extracts live under
        # data/venues/, games under data/games/).
        subprocess.run(["git", "add", str(paths.DATA), str(paths.SITE)], check=True)
        subprocess.run(["git", "commit", "-m", f"NFL auto-update {date_str}: {teams_str}"], check=True)

        # A big Sunday's commit (dozens of teams' CSVs plus several
        # multi-MB regenerated seatmap HTML pages) can push tens of MB in
        # one go, well past git's default 1 MiB http.postBuffer -- surfaces
        # as "RPC failed; HTTP 400" + "unexpected disconnect while reading
        # sideband packet" on every retry below, not a stale-ref problem the
        # rebase can fix. Confirmed live 2026-09-27 (run 36287218818): a
        # 75-file push failed all 3 retries this way, losing that day's
        # scraped data for 5 teams even though the retry-with-rebase logic
        # itself worked correctly. Raise it well above what one day's push
        # could ever need.
        subprocess.run(["git", "config", "http.postBuffer", "524288000"], check=True)

        # A silent push failure here used to just print a message and move
        # on, leaving the whole run reporting "success" while actually
        # losing the commit (including every .scrape_complete marker just
        # written). Confirmed live 2026-09-20: a dropped push on the noon-ET
        # run meant the 6pm-ET run's checkout hard-reset to the old origin
        # state, had no memory that Chiefs/49ers/etc. were already done, and
        # re-launched pregame scrapes for 14 teams hours after kickoff,
        # hitting bot-block/timeout errors across the board. Retry with a
        # rebase in between (handles the common "remote moved on" case from
        # another run pushing first) and treat a push that never lands as a
        # hard failure instead of a silent no-op.
        pushed = False
        for attempt in range(1, 4):
            result = subprocess.run(["git", "push"])
            if result.returncode == 0:
                pushed = True
                break
            print(f"  git push failed (attempt {attempt}/3) — pulling and retrying...")
            subprocess.run(["git", "pull", "--rebase"])
        if pushed:
            print("  Pushed.")
        else:
            print("  git push failed after 3 attempts — today's scraped data and "
                  ".scrape_complete markers were NOT saved. Failing this run so "
                  "it doesn't silently look healthy.")
            failed.append("git-push")

    print("\nAll done.")

    if failed:
        # Without this, a partial failure (e.g. one team's Playwright
        # timeout) still leaves the whole GitHub Actions run marked
        # "success" -- confirmed live, 2026-09-13: the Giants pregame
        # timeout never surfaced as anything but green in the Actions UI.
        # That makes automated monitoring (or just glancing at run status)
        # unable to tell a real failure happened at all.
        print(f"\n{len(failed)} team(s) failed: {', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
