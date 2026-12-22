# Fan XP — Project Context

This file exists so a new Claude Code session (or a new agent with zero prior
context) can pick this project back up without the founder having to
re-explain everything. Read this fully before making changes. Update it
whenever a major decision, architecture change, or hard-won lesson happens —
this file should stay a living, accurate snapshot, not a historical log.

Owner: Aaran Guha (aaranguhaca@gmail.com)

**Read the brain first**: `~/.brain/AGENTS.md` (private repo
`aaranguha/brain`; `gh repo clone aaranguha/brain ~/.brain` if missing,
`git -C ~/.brain pull -q` if present). It holds how Aaran works: what needs
Aaran's approval, shipping/review/testing rules, and decisions already made.
This file is the project's own context.

---

## 1. What this is

**Fan XP finds empty ("no-show") seats at sporting events in real time, and
connects fans in the building with those seats for the second half.**

The core insight: a ticketing platform knows who *bought* a seat. It has no
idea who actually *sat in it*. That gap — sold but empty — is real, measurable,
and currently invisible to teams, broadcasters, and fans. Fan XP measures it
using nothing but public secondary-market data (no integration with a team's
ticketing system required), and turns it into two things:

1. **A sales product for teams**: per-team dashboards showing real no-show
   counts, "phantom revenue" (lost concession/atmosphere value), and
   section-level breakdowns — a data product a team can act on.
2. **A fan product**: a live app where a fan already at the stadium can claim
   a real empty seat for the second half, pay for it, and the seat's actual
   owner (a season ticket holder or reseller) gets a text asking to confirm
   the release for a stadium-credit payout.

**Methodology**: capture the secondary-market (resale) listings for a venue
twice — once ~60 minutes before kickoff/first pitch/tip-off (the baseline: what's
for sale), and again mid-event (currently: NFL ~45 min post-kickoff, other
leagues have their own timing). A seat listed in *both* snapshots was never
claimed or sold to anyone who showed up — that's a confirmed no-show. The
diff between the two snapshots is the whole product.

---

## 2. Current strategic focus (as of 2026-09-10)

**NFL is the active focus.** MLB and WNBA pipelines exist and have real
historical data, but their workflows are **paused** (`gh workflow disable` on
`mlb.yml`, `wnba.yml`).

**NBA restarted 2026-12-07, Hawks and Warriors only** (`NBA_TEAMS`, default
`hawks,warriors`; Hawks for the Atlanta/CREATE-X pilot pitch, Warriors
locally). It now works like NFL: one `30 5 * * *` trigger plus a
`game_date` dispatch input, each game sleeps to tip-off - 60 min, refuses a
baseline within 20 min of tip-off, and the second snapshot is mid-Q2 (live
clock Q2 <=6 min, fallback 40 min after tip-off; was Q2 <=2 min / 52 min,
Warriors 80). The NFL trust gates (`evaluate_snapshot_quality`) apply.
Telegram outcome messages go out for **Warriors games only**
(`NBA_TELEGRAM_TEAMS`). Data commits are titled "NBA auto-update" so the
deploy guard never reverts them. Both runners live on the same Intel Mac, so
`nba.yml`'s orphan cleanup matches `" run_game\.py"` and never NFL's
`nfl_run_game.py`.

**College football (bowl season 2026-27, added 2026-12-22)**: for a Georgia
Tech design-partner pitch. Games are listed by Ticketmaster event in
`scraping/cfb_events.py` (CFP games + big bowls; neutral sites, so no home
team). `cfb_run_game.py` reuses nfl_run_game's snapshot/retry/gate code
(pre-game at kickoff - 60, second snapshot at kickoff + 45, no live clock)
and stores everything with `league="cfb"` in the existing tables (no new
schema). College games ride along in the **NFL job** (`nfl_runner.py`
launches today's `cfb_events.events_on(date)`), because both runners are busy
all day with the NFL and NBA jobs. One Telegram outcome per college game.
`generate_cfb_dashboard.py` builds `docs/cfb.html` (every empty seat with
section/row/seat/price, per-game totals, top sections, conservative recapture
model). Some bowls sell outside Ticketmaster's seat map (the Pinstripe Bowl
page loads but never fetches inventory): smoke-test a new event before adding
it. Add the national championship once its Ticketmaster event exists.

**Go-to-market plan**: pitch smaller/mid-market NFL teams first, potentially
expanding to college football later (feasibility already checked — Ticketmaster's
API returns college football events under the same query the NFL runner uses;
would need a new team/venue config, no new architecture). Pitch materials
should lean on the *methodology* being proven (via MLB/WNBA's real historical
captures) since NFL itself has very little real captured data yet — the season
just started.

**Standing decision — no auction/bidding**: a 60-second live-bidding auction
system was fully built and tested earlier in this project's life, then
explicitly reverted at the founder's request ("let's just have the fixed
price set — we can always add the auction part later if needed"). **Do not
reintroduce auction/bidding logic unless explicitly asked again.** The fan
flow is fixed-price: a fan sees a price, pays it (Stripe auth, captured only
on seller confirmation), done.

---

## 3. Repo layout

```
scraping/         Data extraction: per-league scrapers, dashboard generators,
                  seat-map generators. Runs on self-hosted GitHub Actions
                  runners (see §5). This is the bulk of the codebase.

fanxp_app/        The actual fan-facing product: Flask API (fanxp_api.py),
                  Stripe payment flow, Twilio SMS, Telegram bot integration.
                  Deployed on Render (fanxp-api.onrender.com).

docs/             Static site, deployed to Vercel (fan-xp.vercel.app),
                  auto-deploys on every push to main. Contains the marketing
                  site, all 4 leagues' hub pages, every team's dashboard page,
                  every NFL team's interactive seat map, and the legal pages.
                  This is committed output (generated by scripts in scraping/),
                  not hand-written — don't hand-edit generated pages, fix the
                  generator and regenerate.

requirements.txt          Root-level deps, used by the scraping GitHub Actions
                           workflows (cd into scraping/, but the venv is built
                           at repo root — see any .github/workflows/*.yml).
fanxp_app/requirements.txt  SEPARATE deps file, actually used by Render for
                           the deployed API (render.yaml sets rootDir: fanxp_app).
                           If you add a new Python dependency the API needs,
                           it must go in BOTH files, or Render won't have it.
                           (Confirmed the hard way: stripe was missing from
                           this file and briefly wasn't in the root one either.)
                           Render reinstalls on every deploy, so an unpinned
                           package can change underneath you: stripe jumped to
                           16.0.0 on 2026-10-14 and every seat claim failed at
                           checkout until it was pinned back to 15.6.1.

.github/workflows/  4 league scrapers (nfl.yml, mlb.yml, wnba.yml, nba.yml,
                     the last 3 currently disabled) + smoke-test.yml (see §5).

render.yaml        Render service config for fanxp-api. env vars use
                    `sync: false`, meaning values must be set manually in
                    Render's dashboard — editing this file does NOT push
                    secret values, only declares which keys are expected.
```

Root also has `capability_statement.html` (generated, see §8), `.env` (all
secrets, gitignored, never commit), and `vercel.json` (`outputDirectory: docs`).

---

## 4. The data pipeline, in detail

### 4.1 Scraping core (`scraping/fetch_listings.py`)

Shared by all four leagues. `scrape_listings(event_url, ...)` opens a real
(non-headless on macOS) Playwright browser against a live Ticketmaster event
page and intercepts three XHR calls: inventory facets, pricing facets, and
places (seat-level) facets. Returns `(facets, offer_price_map, places_facets,
embedded_offers)`.

**Critical, hard-won fact about `embedded_offers`**: as of ~September 2026,
Ticketmaster removed the `"section"` field from both the inventory and places
facets responses, which silently broke the old price-to-seat join logic
(confirmed live: 0 of 1228 scraped rows had a price, despite the underlying
price data existing correctly elsewhere). The fix — and now the *primary*
data path — is `build_rows_from_embedded_offers()`, which uses the inventory
response's `_embedded.offer` array (present because the inventory URL
requests `embed=offer`). Each embedded resale offer object carries `section`,
`row`, `seatFrom`/`seatTo`, and price together on the same object, so it needs
no cross-referencing at all. **If prices ever come back empty/None again,
check whether TM changed this response shape again before assuming the old
facet-matching code (`parse_seats`/`parse_facet`, still present as a fallback)
is the problem — it almost certainly isn't the primary path anymore.**

`scrape_from_endpoints()` is a faster re-fetch path (no page navigation, reuses
captured XHR URLs+headers) used only by NBA's halftime re-scrape, to avoid
re-triggering TM bot detection by reloading the page.

### 4.2 Per-league runners

- `nfl_run_game.py` — the most actively developed. Usage:
  `python nfl_run_game.py <team_slug> [YYYY-MM-DD]`. Sleeps until
  `kickoff - 60min` (pre-game scrape), then waits for the second snapshot
  trigger, then scrapes again, compares, and writes to Supabase.
- `mlb_run_game.py`, `wnba_run_game.py` — same shape, different timing
  constants and ESPN/stats-API endpoints for their own live-clock detection.
- `run_game.py` — NBA's (older, more complex; combines geometry + story).
- `nfl_runner.py` / `mlb_runner.py` / `wnba_runner.py` / `daily_runner.py`
  (NBA) — the daily entry points GitHub Actions actually invokes. Each finds
  today's home games via the relevant API and launches one `*_run_game.py`
  subprocess per team, in parallel. **After a team's run succeeds**, the NFL
  runner automatically regenerates that team's dashboard AND interactive seat
  map (see §4.4), then commits and pushes — this is why a real capture shows
  up on the live site automatically, no manual step required.

**Second-snapshot timing, and why it matters more than it sounds**:
- NFL: `HALFTIME_FALLBACK_MIN = 45` (minutes post-kickoff). **This was 70,
  then lowered to 45 on 2026-09-09** after the first real NFL game
  (Seahawks vs Patriots) showed Ticketmaster's own resale listings had
  already collapsed from 181 (pre-game) to 4 real seats by the 71-minute
  mark, and were fully gone (0) hours after the game ended. This strongly
  suggests **Ticketmaster's marketplace itself winds down/closes listings as
  an event proceeds** — not fans failing to show up. 45 minutes is a first
  estimate for roughly halfway through Q2, erring early on purpose. **This
  needs to be re-evaluated after the next real NFL Sunday (2026-09-13, 13
  home games at once) — watch whether 45 min meaningfully improves data
  yield, or whether it needs to move even earlier.**
- ESPN's live scoreboard API (`site.api.espn.com`) is **confirmed blocked**
  (HTTP 403) from the runner machine itself (verified via the smoke-test
  workflow, not just locally) — so NFL and WNBA, which both try to use ESPN
  for precise live-clock detection, always fall back to their fixed-minute
  timer in practice. Only MLB gets real live-clock detection, because it uses
  `statsapi.mlb.com` instead of ESPN.
- **Halftime concurrency cap (2026-10-14)**: on 1 PM Sundays 7-9 games hit
  their halftime scrape within minutes, each opening a full Chrome on the one
  runner Mac; 7-8 teams per Sunday lost their halftime snapshot to
  `Page.goto` timeouts (9/27, 10/4, 10/11). Jitter/retry tweaks didn't fix
  it. `fetch_listings.browser_slot()` now caps concurrent browsers machine-wide
  (`BROWSER_SLOTS`, default 3, fcntl file locks under
  `~/.tm_chrome_profile/.slots`, auto-released if a process dies). Load-tested
  on the runner via `smoke-test.yml` (`parallel=9`): uncapped 8/9 succeeded,
  every scrape ~4x slower, one TM bot block; capped 9/9 in under 5 min.
  Halftime jitter went back to 0-45s. Re-run that load test before changing
  the cap.
  **Root cause found 2026-10-26**: the cap cut failures (7-8 -> 6 on 10/18, 4
  on 10/25) but didn't end them. The logs show the inventory/places XHRs
  were *captured*, then the scrape was discarded on `Page.goto` timing out
  while waiting for the full "load" event (TM's trackers never finish on a
  busy Sunday). Navigation now waits for "domcontentloaded", and a timeout
  is non-fatal once the inventory request is in hand (`_goto_with_retry`'s
  `ready`). First live Sunday with this: 2026-11-01.
- A **plausibility gate** now exists in `nfl_run_game.py`
  (`MIN_HALFTIME_RATIO = 0.15`): if the halftime listing count is below 15%
  of the pre-game count, the code treats this as "marketplace collapsed, not
  real attendance data" and **skips the no-show insert entirely**, sending a
  Telegram explanation instead of recording a fabricated near-100% no-show
  rate. This directly followed the incident above — do not remove this gate
  without a good reason; it is the only thing standing between "TM closed the
  marketplace" and a wildly misleading dashboard number.

### 4.3 Data-integrity bugs found and fixed (worth knowing so history doesn't repeat)

- **Duplicate-insert bug**: `insert_listings()`/`insert_no_shows()` in
  `supabase_client.py` used to blindly insert every time they were called.
  If a game got processed twice (overlapping cron triggers on the same day —
  Sunday fires two NFL triggers; MLB fires up to 6x/day — or a runner re-run
  that reloads its own already-scraped local CSV), the same rows got inserted
  again. **Confirmed in production**: one real Diamondbacks MLB game had
  105,192 "no-show" rows recorded — physically impossible for any stadium.
  Fixed: both insert functions now check for existing rows first and no-op if
  the game/snapshot already has data. **MLB's historical data before this fix
  may still contain corrupted games** — any code that aggregates MLB
  no-show/phantom-revenue totals should filter outliers (see
  `MAX_SANE_NO_SHOWS` pattern in `generate_capability_statement.py`) until
  someone goes back and cleans the historical rows.
- **`halftime`/`mid_game` naming mismatch**: `nfl_run_game.py` writes the
  second snapshot as phase `"halftime"` (matches WNBA's convention), but
  `generate_nfl_story.py` used to read phase `"mid_game"` (MLB's convention).
  This would have made every NFL dashboard show "no data" forever, even after
  a fully successful real capture. Fixed — verify any *new* NFL-related code
  uses `"halftime"`, not `"mid_game"`.
- **Supabase `.maybe_single()` quirk**: in the installed postgrest-py version,
  `.maybe_single().execute()` returns `None` itself (not a response object
  with `.data = None`) when zero rows match. `fanxp_app/fanxp_api.py` has a
  `fetch_one()` helper that handles this correctly — use it, don't call
  `.maybe_single().execute().data` directly, it will crash on a miss.
- **Seat-map section shapes (NFL)** -- *updated 2026-09-27*: the interactive seat-map
  pages (`docs/nfl_{slug}_seatmap.html`) now draw **Ticketmaster's own section outlines
  and labels**, so they look exactly like TM's seat map. Source: every section segment in
  TM's geometry JSON (`data/{slug}/seatmap_geo.json`, the `placeDetailNoKeys` response)
  carries `shapes[].path` (the exact polygon TM draws, in the same 10240x7680 space as the
  seats and the background art) and `shapes[].labels` (text, x, y, size, angle). These are
  keyed by section **name**, so they cover every section: verified 7051/7051 across all 32
  NFL venues, and a real headless browser confirmed every section clickable on all 32 pages.
  `extract_stadium_geo.py` (`tm_outlines()`) writes them as `outlines`, and
  `build_stadium_seatmap.py` draws them over TM's art (`arena_full.svg`).
  - The page shows the full 10240x7680 canvas, like TM. Sections with open seats are TM blue
    (`#026cdf`) with white labels; others stay art-gray with dark labels.
  - A zoomed section turns white, with blue open-seat dots and gray taken-seat dots.
  - One outline can cover several sections (clubs, SRO); clicking it zooms to all of them.
  - Some sections have 2+ outline pieces with their own labels (e.g. Lumen 116-125,
    Gillette 300s). TM's map shows the same duplicates.
  - History: an earlier version matched section names against TM's *background-art* SVG ids.
    Those use inconsistent id schemes and are missing ~1/3 of sections, so that approach is
    still off-limits. Its replacement (min-area rectangles around each section's seats) looked
    blocky and unlike TM; it's now only a fallback in `hulls` for any section without an
    outline, which is currently none.

### 4.4 Dashboards and seat maps (generated output)

- `generate_nfl_story.py`, `generate_mlb_story.py`, `generate_wnba_story.py`,
  `generate_nba_dashboard.py` — one per league, output
  `docs/{league}_{team}_story.html` (or `_dashboard.html` for NBA). Each
  shows: games tracked, total no-shows, avg no-show rate, avg seat value,
  total/avg "phantom revenue" (`no_show_ticket_value + no_show_count * $35
  concession estimate`), a game log table, and a top-no-show-sections table.
  All four follow the same light editorial design system (see §7). NBA has
  its own generator (not folded into the others) specifically to avoid
  touching `generate_team_story.py` (see below).
- `generate_team_story.py` — NBA's older, separate, more complex generator
  that combines the interactive seat visualization *and* dashboard content
  into one page (`docs/{team}_seat_story.html`). This is architecturally
  different from the other three leagues (which split "dashboard" and
  "interactive map" into separate pages) and was deliberately left alone
  when NBA got its own dashboard generator, specifically so the existing,
  working interactive visualization wouldn't be disturbed.
- `extract_stadium_geo.py` + `build_stadium_seatmap.py` — NFL's interactive
  seat map (`docs/nfl_{slug}_seatmap.html`), drawn with TM's own section outlines. See
  §4.3 for the section-shape architecture. When a team has no real completed game yet, sections render
  in a clearly-labeled **preview state** — a deterministic (seeded), honest
  spread of ~22% of lower-bowl sections marked "open," with a legend that
  explicitly says "Empty — preview only" and copy stating "availability shown
  is a preview." **Never remove that labeling** — it's the line between an
  honest placeholder and a page that looks like it's showing real fan data
  when it isn't.
  - **Live per-game data (2026-10-14)**: the runner only commits/rebuilds
    pages after *every* game that day ends (~9:30 PM ET on Sundays), far too
    late for second-half claims. So the seat map now loads each game's open
    seats from the API (`GET /api/nfl/{slug}/games`, `/seats?date=`), which
    reads Supabase directly: halftime no-shows (with real listed prices) plus
    seats owners released. A game picker switches games; today's game polls
    every 60s. The baked-in seats are only a fallback if the API is down, and
    the preview stays when a team has no real game yet. Verified in a real
    browser: 10/11 Steelers matched 2,810 of 2,811 no-shows to seats.
- `generate_capability_statement.py` — the one-page sales collateral
  (`capability_statement.html`, root of repo, NOT in docs/). Fully generic
  (no team name baked in — this was explicitly requested after an earlier
  version was Commanders-specific and had gone stale). Pulls live numbers
  from Supabase each time it's run. **Deliberately excludes MLB from its
  "proof of concept" stats** (`MAX_SANE_NO_SHOWS = 500` filter) because of
  the duplicate-insert corruption described above — only cites sanity-checked
  NBA/WNBA numbers. If you ever want to include MLB numbers in pitch
  material, first confirm the historical corrupted rows have actually been
  cleaned from Supabase, don't just trust the filter to keep working forever
  as more real data accumulates.

---

## 5. Infrastructure

**Self-hosted GitHub Actions runners** (required — Ticketmaster bot-blocks
GitHub's own hosted-runner IP ranges, confirmed via a live 403):

- `intel-mac-runner` — labeled `nfl-runner`. Currently the **sole runner for
  NFL** (label was deliberately moved here from `nfl-mac-runner` at the
  founder's request). `nfl.yml` targets `runs-on: [self-hosted, nfl-runner]`.
- `nfl-mac-runner` — labeled `shared-runner`. Reserved for MLB/WNBA/NBA
  (currently idle since those workflows are disabled). This machine used to
  silently miss every MLB/WNBA/NBA job for an extended period because it was
  never actually registered with the `shared-runner` label the workflows
  require (a runner *being online* and a runner *having the label a workflow
  needs* are two independent things — always check both when a job seems
  stuck `queued`).
- Runner labels can be added/removed via the GitHub API
  (`POST/DELETE .../actions/runners/{id}/labels/...`) without touching the
  physical machine at all — this is how the reassignment above was done.
- `smoke-test.yml` — a standalone, manual-dispatch-only workflow
  (`gh workflow run smoke-test.yml`) that runs a real live scrape against a
  given Ticketmaster event URL, on the actual runner, with zero writes to
  production data/Supabase. Use this to test whether a specific runner's
  network/environment can actually reach Ticketmaster (or ESPN) *without*
  disturbing whatever real job might currently be sleeping on that runner —
  though since a self-hosted runner only handles one job at a time, testing
  this way means briefly canceling any in-progress real job and re-triggering
  it afterward (`gh workflow run nfl.yml` again) once the smoke test finishes.
- **Scheduled triggers fire late, by 2-8h**: the trigger moved to `30 5 * * *`
  (1:30 AM ET) on 9/26 and still lands 6:30-9:30 AM ET. Fine for a noon
  pre-game, but for a big game day it's safer to start the night before:
  `gh workflow run nfl.yml -f game_date=YYYY-MM-DD` (timeout is 1800 min).
  Earlier history: observed every day
  2026-09-13 to 09-24. The old `0 23 * * *` / Sunday `0 17 * * 0` triggers
  landed after kickoff, so "pre-game" scrapes ran after kickoff for every
  primetime and 1 PM ET game (fake ~100% no-show rates for 9/14 Chiefs and
  9/17 Bills; 0 listings for all 9/20 1 PM games). `nfl.yml` now has ONE
  trigger, `0 10 * * *` (6 AM ET), hours ahead of any kickoff; each game
  sleeps until kickoff - 60 min. `nfl_run_game.py` also refuses to take a
  pre-game baseline within `MIN_PREGAME_LEAD_MIN = 20` of kickoff. **Never
  schedule a trigger close to the window it needs to hit.**
- **Job timeout lesson**: `nfl.yml`'s `timeout-minutes` has been raised twice
  — 360 → 720 → 1440 (24h). Each time, a real scenario killed the job before
  it reached its actual work: first a late-firing scheduled trigger, then a
  same-day manual restart hours before a late kickoff. **Whenever you
  manually cancel-and-restart the NFL job** (e.g., to deploy a code fix, or
  to run a smoke test), remember the new job's clock starts over — if you do
  this early in the day before a late primetime kickoff, make sure the
  timeout still covers the gap.

**Deploy guard (2026-11-02)**: `.github/workflows/deploy-guard.yml` runs on
every push to main: both test suites, waits for the Vercel and Render
deploys of that sha (GitHub deployments API), then `scripts/smoke_check.py`
against the live site and API (pages + markers, headless-browser page errors,
`/healthz` commit, `/healthz?deep=1` database check, seat and auth
endpoints). Green moves the `last-good` tag; red reverts that push's commits
on main (never "NFL auto-update" data commits), re-checks, and opens a
"[deploy-guard]" GitHub issue. Render's `healthCheckPath` is plain `/healthz`,
which is liveness only and deliberately doesn't touch Supabase, so a paused
database can't make Render restart a healthy API. Keep both test suites green
and network-free: a flaky test now rolls back good pushes.
Since 2026-11-17 the guard only reverts a push that could have caused the
failure: failing tests always do; a failed deploy or live check only when the
push changed something deployed (`docs/`, `vercel.json`, `fanxp_app/` outside
`tests/`, `render.yaml`). Otherwise it opens a "not caused by" issue and leaves
the push alone (#130 and #137 had reverted good test-only pushes during a
Render outage). The browser check waits for "load", not "networkidle".

**Supabase**: the single source of truth (`games`, `listings`, `no_shows`
tables) for all four leagues. **Real risk, already happened once**: Supabase
free-tier projects auto-pause after roughly a week of inactivity. This
happened mid-project (compounded by MLB/WNBA/NBA being paused and NFL not
having games every day) and took the *entire* product down — Supabase itself,
the deployed Render API, and every dashboard. Resuming it from the Supabase
dashboard ("Restoration in progress") took over 20 minutes for this project's
data size. **If anything reports Supabase as unreachable, check the dashboard
for a paused project before assuming a code bug.**

**Render** (`fanxp-api.onrender.com`): hosts `fanxp_app/fanxp_api.py`.
Free tier — cold-starts after inactivity (can take 30-60s for the first
request). Auto-deploys on push to `main` (confirmed: picks up new commits
within about a minute). Needs its own env vars set manually in the Render
dashboard (see `render.yaml` for the current list); a new secret being added
to `.env` locally does **not** propagate there automatically.

**Vercel** (`fan-xp.vercel.app`): hosts everything in `docs/`. Auto-deploys
on push to `main`. Static only, no server-side logic.

**GitHub repo**: `aaranguha/Fan_XP`, currently **public**. This is a live,
undecided risk for GTM — the full methodology, phantom-revenue formula, and
(depending on what's committed) real captured team data are visible to
anyone, including any team being pitched or any competitor. Not yet decided
whether to make it private; flag this to the founder if it comes up again.

---

## 6. The fan-facing product (`fanxp_app/`)

`fanxp_api.py` is a Flask app with two parallel flows:

1. **Generic/demo flow** (`/api/empty-seats`, `/api/seats/<id>/request`,
   `/webhooks/twilio/sms`) — the *original* build, backs the now-orphaned
   `docs/fanxp_app.html` (nothing on the live site links to it anymore).
   Uses `sth_seat_assignments`, a table only populated by manually running
   `seed_mock_game.py` — not connected to the live scraping pipeline at all.
   Treat this as legacy/demo-only, not the real product surface.
2. **NFL-specific flow** (`/api/nfl/<slug>/request`,
   `/api/nfl/requests/<id>`, `/api/nfl/requests/<id>/respond`,
   `/nfl/respond/<id>`, part of `/webhooks/twilio/sms`,
   `/webhooks/stripe`) — this is the **real, current product**, backing
   `docs/nfl_{slug}_seatmap.html`. This is what should be demoed.

**Accounts and buyer/seller pathways (2026-10-14)**, in
`fanxp_app/fanxp_accounts.py` (Flask blueprint) and `docs/account.html`,
`buy.html`, `sell.html`, `fanxp-auth.js`, `fanxp-account.css`:
- Accounts are **Supabase Auth** users, created/signed in *through our API*
  with the service-role client (`auth.admin.create_user` with
  `email_confirm=True`, sign-in on a throwaway client so the service client
  never picks up a user session). The browser never holds a Supabase key; it
  stores our API's access/refresh tokens in localStorage and sends
  `Authorization: Bearer`. Name, phone and roles (`buyer`, `seller`, or both)
  live in `user_metadata`. No email verification or password reset yet.
- **Buyer**: picks a team, claims on the seat map (name/phone prefilled), sees
  requests and pass codes on buy.html.
- **Seller**: registers seats they hold (`seller_seats`, one owner per seat),
  releases them for a game date at their own price (`seat_releases`; shows as
  open on that game's map), approves requests on sell.html or by SMS. A claim
  on a registered seat routes to that seller (their own `nfl_sellers` row,
  `user_id` set) instead of the demo `STH_PHONE` seller. Payout: release price
  for a release, flat `CREDIT_OFFER` for a no-show.
- **For a real game the claim price is looked up server-side**
  (`lookup_open_seat`): a seller release beats a no-show, and an unlisted seat
  gets a 409. The browser price is only used on the preview map.
- Schema: `fanxp_app/migrations/2026-10-14_accounts.sql`, run by hand in the
  Supabase SQL editor (the API can't run DDL). The public seat endpoints and
  the claim flow tolerate the tables being absent.

**Payment flow**: Stripe Checkout Session created with `capture_method:
manual` — the fan's card is authorized immediately but not charged. Only
when the seller (season ticket holder / reseller) replies YES (via a
tap-to-confirm link in an SMS, or the dry-run-mode `/respond` JSON endpoint)
does `PaymentIntent.capture()` actually charge the card. A NO reply or a
30-minute timeout cancels the hold instead. **Both capture and cancel calls
are wrapped in try/except** (added after a live rehearsal exposed an
unhandled Stripe failure crashing the whole respond flow) — a failed capture
leaves the request in `seller_pinged` rather than falsely marking a seat
confirmed that was never actually paid for.

**Twilio**: `TWILIO_DRY_RUN=true` currently (both locally and on Render) —
SMS is logged, not actually sent. Real delivery needs A2P 10DLC business SMS
registration with Twilio before going live with a real pilot — this has its
own real lead time, start it well before it's actually needed.

**Telegram bot** (`t.me/FanXP_bot`): two features, both wired into the
existing pieces above rather than being a separate system —
1. **Scrape outcome alerts**, sent from `nfl_run_game.py`: exactly ONE
   message per game, for every team, when the game's run ends: ✅ scraped
   (pre-game/halftime/no-show counts), ❌ not scraped (and why), or ⚠️
   scraped but no-shows rejected by a sanity gate. **Founder's standing
   preference (2026-09-24): Telegram carries only these scrape outcomes.**
   No step-by-step progress pings. `notify.yml` (the secrets-free bridge the
   cloud QA/pitch-readiness/digest agents dispatch to) now only logs to the
   job summary, and `data-integrity.yml` / `site-health.yml` alert via GitHub
   issues only. Don't add new Telegram senders without asking.
2. **Natural-language Q&A** about empty seats ("what are the best sections?",
   "what's open in 101-104?") via a webhook (`/webhooks/telegram` in
   `fanxp_api.py`) that Telegram calls when a message arrives. Pulls real
   `no_shows` data for the most recent 49ers game (falls back to `pre_game`
   listings, clearly caveated as "not yet confirmed empty," if halftime data
   doesn't exist yet), hands it to **OpenAI's `gpt-5-nano`** (chosen as the
   cheapest available model — $0.05/1M input tokens), and relays the answer
   back. **Important gotcha**: `gpt-5-nano` needs
   `reasoning_effort="minimal"` explicitly set, or it can spend its entire
   token budget on internal reasoning and return an empty response
   (confirmed live: `finish_reason: "length"`, 0 output text, before this was
   added). One-time webhook registration lives in
   `fanxp_app/set_telegram_webhook.py`; run it again only if the webhook URL
   or secret ever changes.
   Both the bot token and Telegram chat ID, and the OpenAI key, live in
   `.env` locally and as GitHub Actions / Render secrets — never in the repo.

---

## 7. Site design system

Light, editorial theme across the marketing site, all dashboards, and the
capability statement (explicitly **not** applied to the NFL claim/seatmap
page, which was deliberately kept as-is per an early instruction — "keep the
selecting ticket page the same for now" — though the seatmap page has had its
own internal fixes since, just not a visual redesign).

Tokens: `--bg:#fafaf9; --surface:#ffffff; --border:#e7e6e2; --text:#16181c;
--muted:#6d7076; --muted-2:#9a9da3; --accent:#2f5fff (site) or team color
(dashboards)`. Fonts: Newsreader (serif, headlines, weight 500 — swapped from
Fraunces after its italic/"f" glyph looked broken at display sizes),
Inter (sans, body/UI), IBM Plex Mono (tabular numbers/stats). No
glassmorphism, no em dashes, no literal 3-column feature grids, no AI-tell
patterns generally — this was an explicit cleanup pass early in the project
after auditing against a "looks vibecoded" checklist.

---

## 8. Legal / compliance

`docs/privacy.html` and `docs/terms.html` exist, honestly describe actual
current data practices (name/phone collected on claim, Stripe handles
payment directly, Twilio sends SMS, Supabase stores records, no analytics),
and are **explicitly marked as placeholder pending real legal review**. That
review stops being optional once real fans' PII and payments are actually
flowing through the system for a real pilot — don't treat these pages as
sufficient for that.

---

## 9. Open items (accurate as of 2026-10-14)

- First Sunday with the browser-slot cap is 2026-10-18 (11 home games): check
  that the 1 PM games all get a halftime snapshot.
- Accounts: migration applied 2026-10-14 and the full seller -> buyer flow
  verified on the live API. Later: email verification + password reset
  (needs real SMTP in Supabase), seller payouts beyond stadium credit.
  Running a future migration needs the founder (SQL editor) or a
  `SUPABASE_DB_URL` in `.env`; the service key can't run DDL.
- Bad 9/13 rows from the add-on-page bug (Steelers club pass, game 1235;
  Raiders hotel package, 1243) are still in Supabase; the API hides them.
- Unexplained: Titans 9/13 and Cardinals 9/20 had 814/439 halftime listings
  but 0 no-shows; Vikings 9/13 only 49 of 659. Possible seat-join mismatch in
  `compare()` - not yet investigated.
- NBA Launchpad (launchpad.nba.com) 2027 cohort, Fan Connection track:
  applications close 2026-10-16. Founder plans to apply. Fix pitch-readiness
  issues #5 (stale capability statement) and #11 (terms.html says "bid")
  first.
- Repo public/private decision (§5) — still undecided.
- MLB historical no-show data may still contain corrupted rows from the
  duplicate-insert bug (§4.3) — not yet cleaned up.
- MLB/WNBA workflows still paused (§2). NBA restarted 2026-12-07 for Hawks
  and Warriors; widen `NBA_TEAMS` once a week runs clean (no TM blocks).
- Twilio still in dry-run; A2P 10DLC registration not started.
- Stripe still in test mode; no live account yet.
- College football feasibility was checked and looks buildable (§2) but
  nothing has been built for it yet.
