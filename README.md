# Fan XP

Finds seats at sporting events that were **sold but sit empty**, and lets fans
already in the building claim them for the second half.

Live site: https://fan-xp.vercel.app

## Map

```
Fan_XP/
├── AGENTS.md          Main brain: what Fan XP is, why, how the parts connect
├── scrapers/          Captures Ticketmaster listings, finds no-shows, builds pages
│   ├── AGENTS.md        sub-brain
│   └── paths.py         the one place that says where files live
├── data/              Everything the scrapers capture
│   ├── AGENTS.md        sub-brain
│   ├── games/<league>/<team>/<game>/   pre-game, halftime, no-show CSVs
│   └── venues/<league>/<team>/         stadium geometry for seat maps
├── frontend/
│   ├── AGENTS.md        sub-brain
│   ├── site/          The website Vercel serves (dashboards, seat maps, accounts)
│   └── sales/         Capability statement (not served)
├── backend/           API on Render: seat claims, accounts, payments, SMS, bot
│   └── AGENTS.md        sub-brain
├── ops/               Runners, deploy guard, smoke check, cloud agents
│   └── AGENTS.md        sub-brain (also covers .github/workflows/)
└── notes/             Private notes (git-ignored, never published)
```

Top-level config that hosting needs to find here: `render.yaml` (Render),
`vercel.json` (Vercel), `requirements.txt` (workflows), `.env.example`
(which secrets exist).

## For agents

Read `AGENTS.md` first, then the sub-brain of any folder you touch. After
every change, update that folder's sub-brain (what changed and why). Every
`CLAUDE.md` just imports its `AGENTS.md`, so all tools read the same text.
