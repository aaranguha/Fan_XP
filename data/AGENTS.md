# Data: sub-brain (`data/`)

Sub-brain of the main brain (`../AGENTS.md`); read that first. `CLAUDE.md`
here only imports this file. **Update this file whenever the layout or the
meaning of files here changes**, with a dated *Change log* line and the WHY.

---

## What this is, and why it exists

Every file the scrapers capture, in **one shape for every league**, so an
agent can tell from a path what a file is: which league, which team or event,
which game, and whether it's a game capture or a stadium drawing. Supabase is
the source of truth for no-show numbers; these files are the raw captures
behind them, plus the stadium geometry the seat maps are drawn from.

**Why it's separate from the code:** before 2026-12-22, games and stadium
drawings shared folders named after teams (`data/hawks/`, `data/49ers/`),
NBA games sat at the top level while NFL games sat under `data/nfl/`, and an
NBA cleanup step that walked all of `data/` could have deleted NFL folders.

## Layout

```
data/
├── games/<league>/<team-or-event>/
│   ├── game.log                         the runner's log for that team
│   └── <YYYY-MM-DD>_<opponent>_at_<team>/   (college: <YYYY-MM-DD>/)
│       ├── pre_game.csv                 listings ~60 min before the start
│       ├── halftime.csv                 listings at the second snapshot
│       ├── no_shows.csv                 seats in both = confirmed no-shows
│       ├── game_meta.json               opponent, venue, start time, …
│       └── .scrape_complete             written when a game finished cleanly
└── venues/<league>/<team>/
    ├── seatmap_geo.json                 Ticketmaster's seat + section geometry
    ├── arena_full.svg / arena.svg       Ticketmaster's stadium art
    └── seatmap_extract.json             compact seat-map input (NFL)
```

Leagues: `nfl`, `nba`, `cfb` (college events), `mlb`, `wnba`.

## How it connects

- **Written by** `../scrapers/` (always through `scrapers/paths.py`:
  `games_dir(league, team)`, `venue_dir(league, team)`), committed by the
  runners as "NFL auto-update …" / "NBA auto-update …" commits.
- **Read by** the page builders (seat maps read `venues/`; dashboards fall back
  to `games/` when Supabase has no rows).
- **Pushes that only touch `data/`** skip the deploy guard (`paths-ignore`).

## Decisions and lessons (the WHY)

- **Any cleanup must stay inside its own league's folder.** The old NBA
  cleanup walked all of `data/` and deleted 1,191 other-league files in two
  commits before anyone noticed (restored 2026-12-22). Scope every delete to
  `paths.games_dir(<league>)`, and check data commits for unexpected
  deletions.
- **Never edit captured CSVs by hand.** Fix bad data in Supabase (the API
  hides known-bad games) and let the builders regenerate pages.
- **Logs (`*.log`) and `nightly_report.txt` are git-ignored.**

## Change log (newest first, max 20)

- **2026-12-22** Restored 1,191 captured files (past NFL, MLB, WNBA and NBA
  games) that the NBA runner's old cleanup step deleted in its Dec 19 and 20
  data commits (`b981a87`, `8545713`). Why: that cleanup walked all of
  `data/` and treated other leagues' team folders as empty games; Supabase
  was never affected, and the files came back from git history. The new
  layout scopes the cleanup to `data/games/nba/`.
- **2026-12-22** Created: captured files moved out of `scraping/data/` into
  `games/<league>/…` and `venues/<league>/…`. Why: one predictable shape per
  league, games separate from stadium geometry, and no cleanup step can reach
  another league's folders.
