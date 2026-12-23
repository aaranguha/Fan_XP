# Scrapers: sub-brain (data capture + page builders)

Sub-brain of the main brain (`../AGENTS.md`); read that first. `CLAUDE.md`
here only imports this file. **Update this file on every change in this
folder**: keep the WHAT true and add a dated *Change log* line with the WHY.

Captured data now lives in `../data/` (its own sub-brain). The page builders
still live here; phase 2 of the restructure moves them to
`frontend/builders/` and splits this folder into `core/`, `leagues/` and
`tools/`. **Every file path goes through `paths.py`** (`games_dir`,
`venue_dir`, `site_file`, `SALES`); never hand-write `data/...` or site paths.

---

## What this is, and why it exists

This folder **produces the data Fan XP is built on**. For each game it takes
two snapshots of Ticketmaster's resale listings (about 60 minutes before the
start, and again mid-game), compares them, and records seats listed and
unsold in both as confirmed no-shows. Then it builds the static pages that
show the results. It's the bulk of the codebase and the only part that talks
to Ticketmaster.

**Why public resale data:** it needs no team integration, so we could prove
the problem exists before any team signed on. Its limits (only listed seats
are visible; TM closes resale near game time) are why the long-term product
uses the team's own gate-scan data.

## What's here

**Scraping core**
- `fetch_listings.py`: `scrape_listings()` opens a real Chrome (Playwright,
  non-headless on macOS) on a TM event page and intercepts the inventory,
  pricing and places XHRs. Also `browser_slot()` (machine-wide cap on
  concurrent browsers), `_team_profile_path()` (per-team copy of the signed-in
  profile), `find_next_home_game()`, `scrape_from_endpoints()` (NBA keep-alive
  re-fetch without reloading the page).
- `compare_snapshots.py`: `compare()` = seats present in both snapshots.
- `supabase_client.py`: `upsert_game`, `insert_listings`, `insert_no_shows`
  (all skip if rows already exist), `count_listings`.
- `telegram_notify.py`: `send_telegram()`; silently does nothing if the
  Telegram keys aren't in the environment.
- `tm_login.py`: sign in to Ticketmaster in the shared Chrome profile the
  scrapers copy per team.

**League runners** (daily entry point launches one per-game subprocess)
- NFL: `nfl_runner.py` → `nfl_run_game.py <team> [date]`; teams in
  `nfl_teams.py`. Also launches today's college games (below).
- NBA: `daily_runner.py` → `run_game.py <team> [date]`; teams in `teams.py`.
  Limited to `NBA_TEAMS` (default `hawks,warriors`).
- College football: `cfb_events.py` (games by TM event id) →
  `cfb_run_game.py <event_slug>`, launched from `nfl_runner.py`.
- MLB `mlb_runner.py`/`mlb_run_game.py`, WNBA `wnba_runner.py`/
  `wnba_run_game.py`: paused.
- `smoke_test_runner.py`: one real scrape of a URL, no writes (used by
  `smoke-test.yml`).

**Page builders** (write to `../frontend/site/` via `paths.site_file`)
- `generate_nfl_story.py`, `generate_nba_dashboard.py`,
  `generate_mlb_story.py`, `generate_wnba_story.py`: per-team dashboards.
- `extract_stadium_geo.py` + `build_stadium_seatmap.py`: NFL interactive seat
  maps (`frontend/site/nfl_{slug}_seatmap.html`).
- `generate_cfb_dashboard.py`: `frontend/site/cfb.html`.
- `generate_capability_statement.py`: `frontend/sales/capability_statement.html`
  (sales one-pager, not served).
- `generate_team_story.py`: NBA's older combined map + dashboard page; left
  alone on purpose so the working visualization isn't disturbed.
- Others (`generate_bulls_story.py`, `generate_stadium.py`,
  `make_og_image.py`, …) are one-offs.

**Data**: lives in `../data/` (games under `data/games/<league>/`, stadium
geometry under `data/venues/<league>/`); see `../data/AGENTS.md`. Runner
commits push it.

**Tests**: `tests/` (900+), network-free.

## How it connects

- **In:** Ticketmaster (event pages, Discovery API with
  `TICKETMASTER_API_KEY`), ESPN scoreboard (NBA schedule; works from the
  runner as of Dec 2026), the runner's signed-in Chrome profile.
- **Out:** Supabase rows (league `nfl`, `nba`, `cfb`, `mlb`, `wnba`), files in
  `../data/`, pages in `../frontend/site/` (deployed by Vercel), Telegram outcome messages, git commits
  titled "NFL auto-update …" / "NBA auto-update …" (the deploy guard never
  reverts those).
- **Run by:** `.github/workflows/nfl.yml` (intel-mac-runner) and `nba.yml`
  (nfl-mac-runner), both on the Intel Mac. See `../ops/AGENTS.md`.
- **Read by:** the API (`../backend/`) reads the same Supabase rows for live
  seat maps.

## How a game is captured (NFL; others follow it)

1. Daily job starts at 1:30 AM ET (lands 2-8 h late), finds today's games.
2. Each game sleeps until **start - 60 min**, refuses a baseline within
   **20 min** of the start (`MIN_PREGAME_LEAD_MIN`), jitters, scrapes, and
   retries a failed pre-game while the window allows.
3. Second snapshot: NFL and college at **start + 45 min**; NBA when Q2 has
   **≤6 min** left or **40 min** after tip-off (live clock is usually
   unreachable, so the timer applies).
4. `evaluate_snapshot_quality()` gates: no pre-game listings → nothing; second
   snapshot below **15%** of pre-game (`MIN_HALFTIME_RATIO`) → marketplace
   collapsed, record nothing; no-shows above the smaller snapshot → impossible,
   record nothing. Otherwise insert no-shows.
5. One Telegram outcome per game (NFL all teams, NBA **Warriors only**,
   college all games), a `.scrape_complete` marker, then the runner rebuilds
   pages and commits.

## Decisions and hard-won lessons (the WHY)

- **Prices come from `embedded_offers`.** In Sept 2026 TM removed `section`
  from the facets responses and 0 of 1,228 rows had a price. The inventory
  URL requests `embed=offer`; each offer carries section, row, seats and
  price together (`build_rows_from_embedded_offers`). If prices vanish again,
  check TM's response shape first; `parse_seats`/`parse_facet` are fallbacks.
- **45 minutes, not halftime.** First NFL game: 181 listings pre-game, 4 by
  71 minutes, 0 after. TM winds resale down during an event (and takes
  listings down about an hour after the start), so late snapshots fabricate
  near-100% no-show rates. NBA moved earlier for the same reason (Dec 2026).
- **The 15% gate stays.** It's the only thing between "TM closed the
  marketplace" and a wildly wrong dashboard number.
- **Browser-slot cap and "domcontentloaded".** 1 PM Sundays lost 7-8 halftime
  snapshots to `Page.goto` timeouts. `browser_slot()` caps concurrent Chrome
  windows (file locks under `~/.tm_chrome_profile/.slots`); navigation waits
  for `domcontentloaded`, and a timeout is fine once the inventory request is
  captured. Re-run the `smoke-test.yml parallel=9` load test before changing
  the cap.
- **Retry, never lose a day.** One DNS error on the schedule lookup once lost
  7 of 8 games: schedule lookups retry up to 30 min, pre-game scrapes retry
  while the window allows.
- **Inserts are idempotent.** A double-processed MLB game once had 105,192
  "no-shows". Both inserts now skip existing rows; old MLB data may still be
  corrupt (pitch material filters with `MAX_SANE_NO_SHOWS`).
- **Snapshot name is `"halftime"`**, never `"mid_game"` (an old mismatch made
  NFL dashboards show no data).
- **Seat maps use TM's own section outlines** (`shapes[].path`/`labels` from
  `data/venues/nfl/<team>/seatmap_geo.json`, 7,051/7,051 sections). Matching names against TM's
  background-art SVG ids is off-limits (inconsistent, ~1/3 missing).
- **Preview seat maps stay labeled "preview only."** A team without a real
  game shows a seeded placeholder; never let it look like real data.
- **Seat maps load live per-game seats from the API**, because the runner only
  commits after the whole day's games end, too late for second-half claims.
- **NBA cleanup matches `" run_game\.py"`** so it can't kill NFL's
  `nfl_run_game.py` on the shared Mac.
- **Smoke-test every new college event** before adding it: some bowls aren't
  sold on TM's seat map (Pinstripe Bowl loads but never fetches inventory).
- **ESPN team codes differ** ("GS" for the Warriors, also NY, SA, NO, UTAH,
  WSH); `daily_runner.NBA_TRICODE_TO_SLUG` maps both.

## How to run and test

- Tests (same as the deploy guard): from repo root,
  `pip install -r requirements.txt -r backend/requirements.txt pytest`,
  then `cd scrapers && python -m pytest tests -q`. `tests/conftest.py` points
  `paths.py` at a temp layout, so tests never touch real data or the site. Never touch the network in
  tests.
- Scripts run from `scrapers/` with `PYTHONPATH=.` (paths are absolute, so
  the working directory doesn't matter for files).
- Real-scrape check without writes: `gh workflow run smoke-test.yml -f
  event_url=<TM url>`.
- Rebuild a page: `python generate_cfb_dashboard.py`,
  `python build_stadium_seatmap.py <slug>`, etc.

## Open items

- NBA games 12/08 and 12/10 failed at the pre-game step (exit 1); scraping
  works in a smoke test. Logs now print on failure; diagnose from the next run.
- Renew the scraper's TM sign-in before it expires (see the private brain (`~/.brain/memory/systems.md`)).
- Add the CFP national championship to `cfb_events.py` when it's on TM.
- Unexplained 0 no-shows with many listings in both snapshots (Titans 9/13,
  Cardinals 9/20, Giants 11/12): likely a seat-join mismatch in `compare()`.
- Bad 9/13 rows (Steelers club pass game 1235, Raiders hotel package 1243)
  still in Supabase; the API hides them.

## Change log (newest first, max 20)

- **2026-12-22** Moved from `scraping/` to `scrapers/`; data moved out to `../data/` (games/venues per league), site to `../frontend/site/`; added `paths.py`; NBA cleanup now only touches `data/games/nba/` (it used to walk all of `data/` and could have deleted NFL folders). Why: the restructure, and one place for paths.
- **2026-12-22** Added college football: `cfb_events.py`, `cfb_run_game.py`,
  `generate_cfb_dashboard.py`; `nfl_runner.py` launches today's college games.
  Why: college data for a Georgia Tech pitch, without a third runner.
- **2026-12-22** Sub-brain created from the old root `CLAUDE.md`. Why: the
  brain tree; this folder's WHAT and WHY now live next to its code.
- **2026-12-15** `daily_runner.py` prints failed games' log tails and exits 1
  on any failure. Why: two NBA games failed under a green run and their logs
  were deleted by cleanup.
- **2026-12-07** NBA restarted: ET date, `NBA_TEAMS` allowlist, schedule retry,
  earlier second snapshot (Q2 ≤6 min / 40 min; was ≤2 / 52, Warriors 80),
  NFL gates, Warriors-only Telegram, ESPN short team codes. Why: Hawks and
  Warriors data for pitches, safely.
- **2026-11-22** `nfl_runner.py` retries the schedule lookup; pre-game scrapes
  retry. Why: one DNS error lost 7 of 8 games.
- **2026-11-17** Fixed a leaky `nba_api` block in a backfill test. Why: it
  failed in full local runs.
- **2026-11-16** Seat map: section hover prices, ticket-style card with a
  mini-map, smoother zoom. Why: a better demo for CREATE-X.
- **2026-10-26** Navigation waits for `domcontentloaded`; timeouts are fine once
  inventory is captured. Why: busy Sundays never fire "load".
- **2026-10-14** `browser_slot()` cap; seat maps load live per-game seats from
  the API. Why: halftime timeouts on 1 PM slates; same-game data for claims.
- **2026-09-27** Seat maps draw TM's own section outlines. Why: complete,
  clickable, looks like TM.
- **2026-09-24** One Telegram outcome per game, nothing else. Why: founder's
  preference.
- **2026-09-09** NFL second snapshot at 45 min; 15% plausibility gate. Why:
  TM's marketplace collapses during games.
