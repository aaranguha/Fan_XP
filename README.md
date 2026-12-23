# Fan XP

Finds seats at sporting events that were **sold but sit empty**, and lets fans
already in the building claim them for the second half.

Live site: https://fan-xp.vercel.app

## Map

```
Fan_XP/
├── AGENTS.md        Main brain: what Fan XP is, why, how the parts connect
├── scraping/        Captures Ticketmaster listings, finds no-shows, builds pages
│   └── AGENTS.md      sub-brain (scrapers, page builders, captured data)
├── fanxp_app/       Backend API on Render: seat claims, accounts, payments, SMS
│   └── AGENTS.md      sub-brain
├── docs/            The website on Vercel: dashboards, seat maps, accounts
│   └── AGENTS.md      sub-brain
├── .github/         Workflows: daily scrapers, deploy guard, health checks
│   └── AGENTS.md      sub-brain (ops)
├── scripts/         Live-site smoke check used by the deploy guard
└── notes/           Private notes (git-ignored, never published)
```

Top-level config that hosting needs to find here: `render.yaml` (Render),
`vercel.json` + `.vercelignore` (Vercel), `requirements.txt` (workflows),
`.env.example` (which secrets exist).

**Coming in January 2027:** the code moves into `scrapers/`, `backend/`,
`frontend/` (site + page builders), `data/` and `ops/`.

## For agents

Read `AGENTS.md` first, then the sub-brain of any folder you touch. After
every change, update that folder's sub-brain (what changed and why). Every
`CLAUDE.md` just imports its `AGENTS.md`, so all tools read the same text.
