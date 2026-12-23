# Backend API: sub-brain (`backend/`)

Sub-brain of the main brain (`../AGENTS.md`); read that first. `CLAUDE.md`
here only imports this file. **Update this file on every change in this
folder**: keep the WHAT true and add a dated *Change log* line with the WHY.

Moved from `fanxp_app/` on 2026-12-22 (Render's root directory is
`backend`, in `render.yaml`). Phase 2 splits it by feature (`api/`,
`accounts/`, `payments/`, `notifications/`, `bot/`).

---

## What this is, and why it exists

The **live product's server**: a Flask API on Render
(`https://fanxp-api.onrender.com`). It turns captured no-shows into something
a fan can act on during a game: it serves each game's open seats to the seat
maps, takes a fan's claim, holds their card, texts the seat's holder, and
charges only when the holder approves. It also runs accounts (buyers and
sellers) and the Telegram bot.

**Why a server at all** when the site is static: claims need payment holds,
secrets (Stripe, Twilio, Supabase service key) and live data (a game's seats
change mid-game), none of which can live in a static page.

## What's here

- `fanxp_api.py`: the Flask app. Seat claims (`/api/nfl/<slug>/request`),
  request status and seller responses (`/api/nfl/requests/<id>`, `/respond`,
  `/nfl/respond/<id>`), webhooks (`/webhooks/stripe`, `/webhooks/twilio/sms`,
  `/webhooks/telegram`), `/healthz` (and `/healthz?deep=1`). Also the legacy
  demo flow (`/api/empty-seats`, `/api/seats/<id>/request`).
- `fanxp_accounts.py`: Flask blueprint for accounts and seller tools:
  providers + Google OAuth redirect, register/login/refresh, `/api/me`, seller
  seats and releases, seller requests, and the public seat endpoints the maps
  use (`/api/nfl/<slug>/games`, `/api/nfl/<slug>/seats?date=`).
- `fanxp_common.py`: shared helpers (Supabase client, `fetch_one()` etc.).
- `migrations/`: SQL run by hand in the Supabase SQL editor
  (`2026-10-14_accounts.sql`). `fanxp_schema.sql`: base schema.
- `set_telegram_webhook.py`: one-time Telegram webhook registration.
- `seed_mock_game.py`, `fanxp_ping_sth.py`: demo/legacy helpers.
- `requirements.txt`: what **Render** installs (separate from the root one).
- `tests/` (~410), network-free.

## How it connects

- **Reads/writes Supabase** with the service-role key: `games`, `no_shows`,
  `listings` (from the scrapers), `nfl_sellers`, `nfl_seat_requests`,
  `seller_seats`, `seat_releases`, Supabase Auth users.
- **Called by** the website (`../frontend/site/`): seat maps fetch games and seats,
  `fanxp-auth.js` handles sign-in, buy/sell pages call the account endpoints.
- **Calls out to** Stripe (Checkout, manual capture), Twilio (SMS, dry run),
  OpenAI (Telegram Q&A), Telegram.
- **Deployed by** Render on every push to main; the deploy guard waits for that
  deploy and smoke-checks `/healthz`, the deep check, seats and auth.

## How the main flows work

**Claim and payment (the real product):**
1. Fan picks a seat on a seat map and claims it. For a real game the price is
   looked up **server-side** (`lookup_open_seat`): a seller's release beats a
   no-show; a seat that isn't open returns 409. The browser price is only used
   on preview maps.
2. A Stripe Checkout Session with `capture_method: manual` authorizes the card
   without charging it.
3. The seat's holder gets an SMS (a registered seller's own number, otherwise
   the demo `STH_PHONE`) with a tap-to-confirm link.
4. YES → `PaymentIntent.capture()` charges the card and the fan gets a pass
   code. NO or a 30-minute timeout → the hold is cancelled.
5. Payout: the release price for a seller release, a flat `CREDIT_OFFER` for a
   no-show.

**Accounts:** Supabase Auth users created and signed in *through this API*
with the service-role client (sign-in on a throwaway client so the service
client never holds a user session). The browser never sees a Supabase key; it
keeps this API's access/refresh tokens and sends `Authorization: Bearer`.
Name, phone and roles (`buyer`, `seller`) live in `user_metadata`.

**Telegram bot** (`t.me/FanXP_bot`): answers plain-English questions about
empty seats ("what's open in 101 to 104?") from real `no_shows` data for the
latest 49ers game, using OpenAI `gpt-5-nano`.

## Decisions and hard-won lessons (the WHY)

- **Charge only on approval** (manual capture), so a fan never pays for a seat
  the holder didn't release.
- **Capture and cancel are wrapped in try/except.** A live rehearsal crashed
  the respond flow on a Stripe error; a failed capture now leaves the request
  `seller_pinged` instead of marking an unpaid seat confirmed.
- **Server-side pricing for real games**, so nobody can claim a seat at a
  price they made up in the browser.
- **Pin everything in `requirements.txt`.** Render reinstalls on every deploy;
  unpinned stripe jumped to 16.0.0 and broke every checkout (pinned 15.6.1).
  An API dependency must be in this file **and** the root one.
- **`/healthz` is liveness only** (Render's health check). `/healthz?deep=1`
  checks Supabase. Why: a paused database shouldn't make Render restart a
  healthy API.
- **Use `fetch_one()`**, not `.maybe_single().execute().data`: this postgrest
  version returns `None` itself on no match and crashes.
- **`gpt-5-nano` needs `reasoning_effort="minimal"`**, or it can spend its
  whole budget thinking and return an empty answer.
- **Migrations are run by Aaran** in the Supabase SQL editor; the service key
  can't run DDL. Endpoints tolerate the account tables being absent.
- **The legacy demo flow** (`sth_seat_assignments`, `seed_mock_game.py`,
  `docs/fanxp_app.html`) isn't connected to real data. Don't demo it.

## How to run and test

- Tests: from repo root, install both requirements files plus `pytest`, then
  `cd backend && python -m pytest tests -q`. Network-free.
- Env vars are set by hand in Render's dashboard (`render.yaml` only declares
  the names). Adding one to `.env` does not reach Render.
- `TWILIO_DRY_RUN=true` locally and on Render: SMS is logged, not sent.

## Open items

- Twilio A2P 10DLC registration not started (needed before real SMS).
- Stripe still in test mode.
- Google sign-in: needs a Google Cloud OAuth client and the Google provider
  enabled in Supabase (setup values: the private brain (`~/.brain/memory/systems.md`)).
- No email verification or password reset (needs real SMTP in Supabase).
- Claims are NFL-only; NBA and college seats aren't claimable yet.

## Change log (newest first, max 20)

- **2026-12-22** Moved from `fanxp_app/` to `backend/`; `render.yaml` rootDir updated. Why: the restructure.
- **2026-12-22** Sub-brain created from the old root `CLAUDE.md`. Why: the brain
  tree; the backend's WHAT and WHY now live next to its code.
- **2026-11-02** `/healthz` made liveness-only, `?deep=1` added; deploy guard
  checks both. Why: a database pause shouldn't restart a healthy API.
- **2026-10 (late)** Google OAuth sign-in endpoints added (provider still disabled
  in Supabase). Why: founder asked for real Google sign-in.
- **2026-10-14** Accounts and buyer/seller paths, server-side claim pricing,
  live per-game seat endpoints; Stripe errors return 502 and delete the
  request row; stripe pinned to 15.6.1. Why: real product flows, and the
  stripe 16.0.0 checkout outage.
