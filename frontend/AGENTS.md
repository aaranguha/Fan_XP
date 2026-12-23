# Frontend: sub-brain (`frontend/site/` website, `frontend/sales/`)

Sub-brain of the main brain (`../AGENTS.md`); read that first. `CLAUDE.md`
here only imports this file. **Update this file on every change in this
folder**: keep the WHAT true and add a dated *Change log* line with the WHY.

`site/` is what Vercel serves (`vercel.json` outputDirectory
`frontend/site`); moved from `docs/` on 2026-12-22 with **every file name
kept, so public URLs didn't change**. `sales/` holds the capability statement
(not served). The page builders still live in `../scrapers/`; phase 2 moves
them to `frontend/builders/`.

---

## What this is, and why it exists

The **public website**, `https://fan-xp.vercel.app`, served as static files by
Vercel straight from this folder on every push to main. It's how teams,
programs and fans see Fan XP: the marketing site, league hubs, per-team
dashboards, the interactive NFL seat maps where fans claim seats, the college
football dashboard, accounts, and legal pages.

**Why static:** fast, free and simple to host. Anything needing secrets or
live data goes through the API (`../fanxp_app/`); pages call it from the
browser.

## What's here

**Generated pages in `site/`: never hand-edit; fix the builder in `../scrapers/` and rebuild**
- `nfl_{slug}_seatmap.html` (32): interactive NFL seat maps
  (`build_stadium_seatmap.py`).
- `nfl_*_story.html`, `nba_*_dashboard.html`, `mlb_*_story.html`,
  `wnba_*_story.html`, `*_seat_story.html` (~130): team dashboards.
- `cfb.html`: college football dashboard (`generate_cfb_dashboard.py`).
- `stadium_magic_*.html`, `magic_seats.html`, `dashboard_magic.html`: older
  one-off generated pages.

**Hand-written pages: edit directly**
- `index.html` (home), `nfl.html`, `nba.html`, `mlb.html`, `wnba.html` (league
  hubs).
- `account.html`, `buy.html`, `sell.html` + `fanxp-auth.js`,
  `fanxp-account.css`: accounts and buyer/seller pages.
- `privacy.html`, `terms.html`: placeholder legal pages (marked as pending
  legal review).
- `app.html`, `fanxp_app.html`: legacy demo app (not linked; don't demo).
- `manifest.webmanifest`, `sw.js`, `icons/`, `og.png`: app install and sharing.

## How it connects

- **Built by** `../scrapers/` builders, which read Supabase and write here;
  the runner commits them after each game day.
- **Calls** the API at `https://fanxp-api.onrender.com`: seat maps load each
  game's open seats (`/api/nfl/<slug>/games`, `/seats?date=`, polling every
  60 s on game day), claims go to `/api/nfl/<slug>/request`, account pages use
  the auth and seller endpoints through `fanxp-auth.js`.
- **Checked by** the deploy guard on every push touching this folder
  (`ops/smoke_check.py` loads key pages, checks markers, and runs a
  headless browser for page errors).

## Design system (dashboards, marketing pages, capability statement)

Light, editorial look. Tokens: `--bg:#fafaf9; --surface:#fff;
--border:#e7e6e2; --text:#16181c; --muted:#6d7076; --muted-2:#9a9da3;
--accent:#2f5fff` (or a team color on dashboards). Fonts: **Newsreader**
(headlines, weight 500), **Inter** (body/UI), **IBM Plex Mono** (numbers).
**No em dashes, no glassmorphism, no three-column feature grids, no AI-tell
copy.** Why: an early "looks vibecoded" audit. The NFL seat map page keeps its
own Ticketmaster-like look on purpose ("keep the selecting ticket page the
same").

## Decisions and hard-won lessons (the WHY)

- **Preview seat maps stay clearly labeled** ("Empty: preview only") when a
  team has no real game. It's the line between an honest placeholder and fake
  data.
- **Seat maps use live API data**, with baked-in seats only as a fallback,
  because pages are only rebuilt after a whole game day ends.
- **Seat maps draw Ticketmaster's own section outlines** so every section is
  clickable and familiar.
- **Legal pages are placeholders.** They describe real practices honestly, but
  need real legal review before real fans' payments and data flow.
- **URLs never change.** Pages have been shared with programs, investors and
  teams; keep file names in `site/` stable (or add Vercel redirects).
- **This brain sits outside `site/`** so it's never published.

## How to check changes

- Serve locally: `cd frontend/site && python3 -m http.server`, then drive pages with
  Playwright at 1360 px and 390 px wide; collect page errors (there should be
  none) and look at the screenshots. No horizontal scroll on phones.
- After pushing, watch the deploy guard and fetch the live URL.

## Open items

- `index.html` doesn't link to `cfb.html` yet (share the URL directly for now).
- Legal review before a real pilot.

## Change log (newest first, max 20)

- **2026-12-22** `docs/` moved to `frontend/site/` (same file names, same URLs); capability statement to `frontend/sales/`; this brain moved out of the served folder. Why: the restructure.
- **2026-12-22** `cfb.html` added (college football dashboard). Why: show value
  per empty seat for a Georgia Tech pitch.
- **2026-12-22** Sub-brain created; `.vercelignore` keeps brain files off the
  site. Why: the brain tree.
- **2026-11-16** 49ers seat map: hover prices, ticket card, smooth zoom (other
  teams pick it up on rebuild). Why: a better live demo.
- **2026-10-14** Accounts pages (`account`, `buy`, `sell`); seat maps load live
  per-game seats with a game picker. Why: buyer/seller paths and same-game
  data for claims.
- **2026-09-27** Seat maps switched to TM's own section outlines. Why: complete
  and clickable.
