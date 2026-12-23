import os
import sys

# Allow tests to `import compare_snapshots`, `import teams`, etc. regardless
# of the directory pytest is invoked from.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pathlib

import pytest

import paths as _paths


@pytest.fixture(autouse=True)
def _relative_repo_layout(monkeypatch):
    """Point paths.py at relative folders, so tests that chdir into a tmp dir
    and build fake data there use the same layout as production
    (data/games/<league>/..., data/venues/<league>/..., ../docs → site)
    without ever touching the real repo's data or website."""
    monkeypatch.setattr(_paths, "DATA", pathlib.Path("data"))
    monkeypatch.setattr(_paths, "GAMES", pathlib.Path("data") / "games")
    monkeypatch.setattr(_paths, "VENUES", pathlib.Path("data") / "venues")
    monkeypatch.setattr(_paths, "SITE", pathlib.Path("..") / "docs")
    monkeypatch.setattr(_paths, "SALES", pathlib.Path(".."))
