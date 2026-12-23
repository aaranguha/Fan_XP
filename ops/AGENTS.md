# Ops: sub-brain (workflows, runners, deploy guard, cloud agents)

Sub-brain of the main brain (`../AGENTS.md`); read that first. `CLAUDE.md`
here only imports this file. Covers `../.github/workflows/` (GitHub requires
workflows there) and this folder (`smoke_check.py` + tests).
**Update this file on every change to either**: keep the WHAT true and add a
dated *Change log* line with the WHY.

Moved here from `.github/` and `scripts/` on 2026-12-22.

---

## What this is, and why it exists

Ops keeps Fan XP **running without Aaran watching**: it starts the daily
scrapers on the self-hosted runner, checks every push and rolls back bad
ones, watches data and site health, and is where the cloud agents act.
**Why it matters so much:** a game's data can only be captured during the
game. A job that doesn't run loses that day for good.

## What's here

| Workflow | Schedule | Runs on | Job |
|---|---|---|---|
| `nfl.yml` | `30 5 * * *` (1:30 AM ET) + manual `game_date` | `intel-mac-runner` (`nfl-runner`) | NFL games + today's college games |
| `nba.yml` | `30 5 * * *` + manual `game_date`, `teams` | `nfl-mac-runner` (`shared-runner`) | NBA (Hawks, Warriors) |
| `mlb.yml`, `wnba.yml` | several daily (disabled) | `shared-runner` | paused leagues |
| `smoke-test.yml` | manual (`event_url`, `parallel`) | `nfl-runner` | one real scrape, no writes |
| `deploy-guard.yml` | every push to main | GitHub-hosted (`ubuntu-24.04`) | tests → wait for deploys → live smoke check → keep or revert |
| `data-integrity.yml` | every 12 h | GitHub-hosted | auto-clean impossible no-show rows, file `[data-integrity]` issue |
| `site-health.yml` | every 12 h | GitHub-hosted | live site/API checks, issues on failure |
| `notify.yml` | manual | GitHub-hosted | logs a message to the job summary only (no Telegram) |

`ops/smoke_check.py`: the live check the deploy guard runs (pages +
markers, headless-browser page errors, `/healthz` commit, `/healthz?deep=1`,
seat and auth endpoints). Tests in `ops/tests/`.

**Cloud agents** (scheduled, they read this repo and the private brain):
runner health monitor (every 6 h), QA agent (every 12 h, adds tests),
pitch-readiness agent (daily, read-only), nightly digest (daily). Setup and
status: the private brain (`~/.brain/memory/systems.md`).

## The runners

Both self-hosted runners (`intel-mac-runner`, label `nfl-runner`, and
`nfl-mac-runner`, label `shared-runner`) run on **one Mac**, each as a
launchd service that runs one job at a time. **Why self-hosted:**
Ticketmaster blocks GitHub's own runner IPs. Machine and access details:
the private brain (`~/.brain/memory/systems.md`).

## Decisions and hard-won lessons (the WHY)

- **Scheduled triggers land 2-8 hours late.** Early triggers once ran
  "pre-game" scrapes after kickoff and fabricated ~100% no-show rates. One
  early trigger, hours ahead of any game, and each game sleeps until its own
  window. For a big day, start it the night before:
  `gh workflow run nfl.yml -f game_date=YYYY-MM-DD`. Never schedule close to
  the window a job must hit.
- **Timeouts are 1,800 minutes.** 360, 720 and 1,440 each killed a real job
  (late trigger, same-day restart before a late kickoff). A manual restart
  resets the clock.
- **A runner online isn't a runner with the right label.** `shared-runner`
  once silently missed every job because the label was missing. Labels can be
  changed through the GitHub API without touching the machine.
- **Runners once went offline for two weeks unnoticed** (queued jobs cancel
  after 24 h, which looked like nothing). The runner Mac must stay plugged in,
  awake, auto-login and auto-restart. The monitor treats offline runners and
  stuck/cancelled jobs as failures.
- **A dead job can look "in progress"** after the Mac restarts. Check for a
  `Runner.Worker` process; cancel the ghost and re-dispatch.
- **Smoke tests use the NFL runner.** Don't run one while a game job is
  sleeping there; it queues behind it (or competes for browser slots).
- **Deploy guard rules:** failing tests always revert; a failed deploy or live
  check only reverts a push that changed something deployed
  (`frontend/site/`, `vercel.json`, `backend/` outside `tests/`, `render.yaml`); otherwise it
  opens a "not caused by" issue. It never reverts "NFL auto-update" or "NBA
  auto-update" commits. Tests must stay network-free, or a flaky test rolls
  back good pushes.
- **Telegram carries only per-game scrape outcomes** (founder's rule). No
  workflow or agent sends progress pings; alerts go to GitHub issues.
- **Cloud agents can be switched off without warning** by the platform; only
  Aaran can turn them back on. Check they're running after any incident.

## How to run and check

- Runner status: `gh api repos/aaranguha/Fan_XP/actions/runners`.
- Recent runs: `gh run list -w nfl.yml -L 5` (same for `nba.yml`).
- Real-scrape test: `gh workflow run smoke-test.yml -f event_url=<url>`.
- Guard result after a push: `gh run list -w deploy-guard.yml -L 1`, then
  `gh run watch <id> --exit-status`.

## Open items

- Upgrade the monitor agent to watch NBA and offline runners, and add runner
  status to the nightly digest (blocked on agent setup; see the private brain).
- Runner machine follow-ups: see the private brain.
- `nba.yml` doesn't upload game logs as artifacts (failed-game logs print in
  the job output instead).

## Change log (newest first, max 20)

- **2026-12-22** Restructure: workflows now `cd scrapers`, test `scrapers/` and `backend/`, run `ops/smoke_check.py`, ignore `data/**` pushes, treat `frontend/site/` as the site and `backend/` as the API. Why: the restructure.
- **2026-12-22** `nfl.yml` cleanup also kills `cfb_run_game.py`, and uploads
  college game logs. Why: college games run inside the NFL job.
- **2026-12-22** Sub-brain created. Why: the brain tree.
- **2026-12-07** `nba.yml` re-enabled with the NFL-style trigger, 1,800-min
  timeout, Telegram secrets, `teams` input and orphan cleanup safe for the
  shared Mac; deploy guard protects "NBA auto-update". Why: NBA restart.
- **2026-12-07** Runners back online after two weeks offline. Why: nobody
  noticed the outage.
- **2026-11-22** Monitor routine rewritten: re-dispatch a failed game day,
  never "no fix needed" for lost data, no smoke tests during game jobs. Why:
  7 of 8 games lost to one DNS error.
- **2026-11-17** Deploy guard reverts only pushes that could have caused the
  failure; browser check waits for "load". Why: false rollbacks (#130, #137).
- **2026-11-02** Deploy guard created. Why: the site must always work.
- **2026-09-26** NFL trigger moved to `30 5 * * *`; timeout 1,800. Why: late
  triggers and killed jobs.
