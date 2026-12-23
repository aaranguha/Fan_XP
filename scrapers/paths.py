"""
paths.py

The one place that knows where things live in the repo. Every scraper and
page builder builds file paths through these helpers instead of hand-writing
"data/..." or "../docs/...", so the next folder move is a one-line change.

Layout (since the 2026-12-22 restructure):
    data/games/<league>/<team-or-event>/<game folder>/   captured CSVs + game.log
    data/venues/<league>/<team>/                         stadium/arena geometry
    frontend/site/                                       what Vercel serves
    frontend/sales/                                      sales collateral (not served)

Paths are absolute, so scripts work from any working directory.
"""

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
GAMES = DATA / "games"
VENUES = DATA / "venues"
SITE = REPO / "frontend" / "site"
SALES = REPO / "frontend" / "sales"


def games_dir(league: str, slug: str | None = None) -> str:
    """Captured games for a league, or for one team/event in it."""
    p = GAMES / league
    return str(p / slug if slug else p)


def venue_dir(league: str, slug: str) -> str:
    """Stadium or arena geometry for one team."""
    return str(VENUES / league / slug)


def site_file(name: str) -> str:
    """A file in the published website (frontend/site/)."""
    return str(SITE / name)
