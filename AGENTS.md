# Fan XP: main brain

This is the **main brain** for the whole Fan XP codebase. Any agent (Claude
Code, Codex, Cursor, anything else) reads this first. `CLAUDE.md` in the same
folder only imports this file, so every tool sees the same text.

Owner: Aaran Guha

**Public vs private:** this repo is public. Code facts and the reasons
behind them live here; anything about machines, accounts, keys, security or
incidents lives only in the private brain (`aaranguha/brain`). Never add
hostnames, SSH details, project IDs, account or incident details to these
files.

**Before this file, read the personal brain** at `~/.brain/AGENTS.md`
(private repo `aaranguha/brain`; `gh repo clone aaranguha/brain ~/.brain` if
missing, `git -C ~/.brain pull -q` if present). It says how Aaran works:
what needs approval, shipping/review/testing rules, decisions already made.

---

## How the brain tree works (read this, then follow it on every change)

Fan XP is split into areas. Each area folder has its own **sub-brain**
(`AGENTS.md`, imported by that folder's `CLAUDE.md`) that explains the
**WHAT** (what lives there, how it works, how to run and test it) and the
**WHY** (why it exists, why it's built this way, the hard-won lessons).

| Area | Folder | What's in it | Sub-brain |
|---|---|---|---|
| Scrapers | `scrapers/` | Data capture, per-league runners, page builders (for now), `paths.py` | `scrapers/AGENTS.md` |
| Data | `data/` | `games/<league>/…` captured games, `venues/<league>/…` stadium geometry | `data/AGENTS.md` |
| Frontend | `frontend/` | `site/` (what Vercel serves), `sales/` (capability statement) | `frontend/AGENTS.md` |
| Backend | `backend/` | Flask API on Render: claims, accounts, payments, SMS, bot | `backend/AGENTS.md` |
| Ops | `ops/` + `.github/workflows/` | Workflows, runners, deploy guard, smoke check, cloud agents | `ops/AGENTS.md` |

**Phase 2 (no special window needed):** split inside areas: page builders to
`frontend/builders/`, `scrapers/` into `core/`, `leagues/`, `tools/`, and
`backend/` by feature. Code changes, not moves, so any quiet day works.

Also at the top level: `README.md` (the human-readable map), `notes/`
(Aaran's private notes, git-ignored, never read or published by agents unless
asked), and config that hosting requires at the root (`render.yaml`,
`vercel.json`, `.vercelignore`, `requirements.txt`, `.env.example`).

**The rule, for every change made through any prompt:**
1. Update the **sub-brain of every folder you touched**: fix the WHAT so it's
   still true, and add a dated line to its *Change log* saying what changed
   and **why**.
2. If the change crosses areas, changes the product, or changes a decision,
   also update **this main brain** (the relevant section plus its change log).
3. Keep each change log to the **20 newest entries**. When adding a 21st,
   fold the oldest into the WHAT/WHY text above it (if it still matters) and
   delete it. Git keeps the full history.
4. Write for an agent with zero context: plain words, the reason behind every
   rule, and the incident that taught it.
5. Never put secret values in any brain file.

---

## 1. What Fan XP is, and why

**Fan XP finds seats at sporting events that were sold but sit empty
("no-shows"), and connects fans already in the building with those seats for
the second half.**

The insight: a ticketing system knows who *bought* a seat, not who *sat* in
it. That gap is real, measurable, and invisible to teams, broadcasters and
fans. Fan XP measures it from public resale data alone (no team integration
needed) and turns it into:

1. **A product for teams:** dashboards of real no-show counts, lost value and
   section-level breakdowns.
2. **A product for fans:** a live seat map where a fan in the stadium claims a
   confirmed-empty seat for the second half, pays, and the seat's holder
   approves the release and gets paid.

**Method (the whole product rests on this):** capture every resale listing
for an event about 60 minutes before the start, and again mid-game. A seat
listed and unsold in **both** snapshots was bought by someone who didn't use
it and couldn't sell it: a confirmed no-show. We only see seats that were
listed for resale, so real no-shows are higher; a team's gate-scan data would
show all of them.

## 2. Current focus and standing decisions

- **NFL is the main league** (every home game, all 32 teams).
- **NBA restarted 2026-12-07 for the Hawks and Warriors only**, to keep
  Ticketmaster traffic low. Hawks for the Atlanta/CREATE-X pitch, Warriors
  locally. Widen after a clean week.
- **College football (bowl season 2026-27)**: 15 CFP and bowl games, for a
  Georgia Tech design-partner pitch. Dashboard at `frontend/site/cfb.html`.
- **MLB and WNBA are paused** (workflows disabled). Their historical data is
  real; MLB's pre-fix data may contain duplicate-insert corruption.
- **Founder's focus through end of 2026 is customer discovery**; the cloud
  agents keep building in the background.
- **Business model insight (2026-12-21 model):** a fee on second-half seat
  sales alone is small (tens to low hundreds of thousands a year across the
  NFL and NBA even at base rates). The money is **team-side**: subscriptions
  for no-show data (and later prediction) plus revenue share. Pilots should be
  measured on what teams report upward: season ticket renewals, per-fan
  spending, full-looking buildings, visibility into who shows up.
- **Ticketmaster closes resale around game time and scanned tickets can't be
  transferred**, so the second-half handoff only works with the team (transfer
  rules, gate scans). A team partnership is required, not optional.
- **No auction or bidding.** It was built and reverted at the founder's
  request. Fixed price only, unless the founder asks again.
- **Repo is public** (methodology visible to anyone). Undecided whether to
  make it private; raise it, don't decide it.
- **Public URLs never change.** Site pages have been shared with programs,
  investors and teams; file names in `frontend/site/` stay stable.

## 3. How the parts connect

```
Ticketmaster event pages
        │  (Playwright on the self-hosted Intel Mac runner)
        ▼
scrapers/   pre-game + mid-game snapshots → compare → trust gates
        │   (files written to data/games/…, geometry in data/venues/…)
        │
        ▼
Supabase    games, listings, no_shows (league = nfl/nba/cfb/mlb/wnba)
   │                                   │
   │ read by page builders             │ read live by the API
   ▼                                   ▼
frontend/site/  (static, Vercel)   backend/  (Flask API on Render)
   │  seat maps call the API ◄─────────┘   accounts, claims, Stripe, Twilio,
   │                                        Telegram bot
   ▼
fan-xp.vercel.app
```

Ops ties it together: GitHub Actions workflows start the daily scrapers on
the runner, the deploy guard checks every push to main, cloud agents monitor
and add tests. Details in each sub-brain.

## 4. Cross-cutting facts

- **Secrets** live in `.env` locally (gitignored), in GitHub Actions secrets
  (scrapers), and in Render's dashboard (API). Adding one locally does not
  propagate anywhere. Which machine has which keys: the private brain (`~/.brain/memory/systems.md`).
- **Two requirements files:** root `requirements.txt` (workflows) and
  `backend/requirements.txt` (Render). An API dependency goes in both,
  pinned (unpinned stripe 16.0.0 once broke every checkout).
- **Supabase free tier auto-pauses** after about a week idle and takes the
  whole product down; restoring took 20+ minutes. If anything says Supabase is
  unreachable, check for a paused project first.
- **Ticketmaster sign-in for scraping** is saved in the runner's Chrome profile
  and expires periodically; renew it with `tm_login.py` (dates and account
  details: the private brain (`~/.brain/memory/systems.md`)).
- **Network note:** this laptop's git fetch can fail on flaky Wi-Fi. Pushing a
  branch and merging it on GitHub works when fetch doesn't.

## 5. Open items

- NBA: Hawks 12/08 and Warriors 12/10 failed right at the pre-game scrape;
  scraping itself works (smoke test). Failed-game logs now print in the job
  output; next games reveal the cause.
- Cloud agents and runner-machine follow-ups: see the private brain (`~/.brain/memory/systems.md`).
- Add the CFP national championship to `scrapers/cfb_events.py` once it's on
  Ticketmaster.
- Twilio still dry-run (A2P 10DLC not started); Stripe still test mode.
- Google sign-in needs a Google Cloud OAuth client and Supabase provider setup
  (Aaran).
- Repo public/private decision.
- MLB historical rows possibly corrupted; not cleaned.
- Restructure phase 2 (builders to `frontend/builders/`, `scrapers/` into
  `core/`/`leagues/`/`tools/`, `backend/` by feature).

## Change log (cross-cutting; newest first, max 20)

- **2026-12-22** Restructure phase 1: `scraping/` → `scrapers/`, captured data →
  `data/games/<league>/` and `data/venues/<league>/`, `docs/` →
  `frontend/site/` (URLs unchanged), `fanxp_app/` → `backend/`, `scripts/` →
  `ops/`; all paths go through `scrapers/paths.py`; workflows, deploy guard,
  Render and Vercel config updated. Why: each folder has one job an agent can
  find; done on a no-game day so nothing live broke.
- **2026-12-22** Top level tidied: deleted unused Railway config (`Dockerfile`,
  `railway.toml`), moved personal notes into git-ignored `notes/`, added
  `README.md` as the map, hid caches in VS Code. Why: opening the folder
  should show the areas, not clutter; the full folder move waits for
  2027-01-15 so nothing live breaks during bowl season.
- **2026-12-22** Brain tree created: this main brain plus sub-brains per area,
  `AGENTS.md` canonical with `CLAUDE.md` importing it. Why: one source of
  truth any tool can read, and every change records its WHY next to the code.
- **2026-12-22** College football added (15 games, `league="cfb"`, runs inside
  the NFL job, `docs/cfb.html`). Why: college data for a Georgia Tech pitch.
- **2026-12-21** Pilot metrics and business model: lead with renewals,
  per-fan spending and visibility; revenue from teams, not fan fees. Why: the
  conservative model showed marketplace fees alone are small.
- **2026-12-15** NBA failures made visible (logs printed, job goes red). Why:
  two games failed silently under a green run.
- **2026-12-07** NBA restarted (Hawks, Warriors) with NFL-style timing and
  gates; Warriors-only Telegram; ESPN team codes fixed. Why: Atlanta and local
  pitch data, without heavy TM traffic.
- **2026-12-04** Founder focuses on customer discovery; agents keep building.
- **2026-11-22** Schedule lookup retries; monitor re-dispatches failed game
  days. Why: one DNS error lost 7 of 8 games.
- **2026-11-17** Personal brain (`aaranguha/brain`) created; deploy guard only
  reverts pushes that could have caused a failure. Why: drifting instructions
  across tools, and false rollbacks of test-only pushes.
- **2026-11-16** Seat map polish (hover prices, ticket card, smooth zoom).
  Why: a better live demo for CREATE-X.
- **2026-11-02** Deploy guard added. Why: the site must always work; bad
  pushes roll back automatically.
- **2026-10-14** Accounts with buyer/seller paths, live per-game seat maps,
  browser-slot cap, stripe pinned. Why: real product flows, and second-half
  claims need same-game data.
- **2026-09-27** Seat maps drawn with Ticketmaster's own section outlines. Why:
  every section clickable and looks like TM.
- **2026-09-24** Telegram carries only per-game scrape outcomes. Why: founder
  didn't want every little update.
- **2026-09-09** NFL second snapshot moved to 45 min after kickoff. Why: TM's
  marketplace thins out as the game goes on; later snapshots fabricate
  no-shows.
