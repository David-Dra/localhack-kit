"""scripts/dashboard.py renders the team dashboard from repo data; no gh call, no network."""

import importlib.util
from datetime import UTC, datetime

from kit.config import ROOT

_spec = importlib.util.spec_from_file_location("dashboard", ROOT / "scripts" / "dashboard.py")
dashboard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dashboard)

DATA = {
    "merged": [
        {
            "number": 96,
            "title": "Homebase as the main thing",
            "author": {"login": "David-Dra"},
            "mergedAt": "2026-12-11T13:26:00Z",
        }
    ],
    "open_prs": [{"number": 104, "title": "Repo polish", "author": {"login": "rhaveen-sa"}, "isDraft": True}],
    "issues": [
        {"number": 99, "title": "Hand Picked: scorer", "assignees": [], "labels": [{"name": "task"}]},
        {"number": 100, "title": "Hand Picked: page", "assignees": [{"login": "fdddf"}], "labels": []},
        {"number": 105, "title": "Team dashboard", "assignees": [], "labels": [{"name": "dashboard"}]},
    ],
    "commits": [
        {
            "author": {"login": "David-Dra"},
            "commit": {"message": "Homebase\n\nbody", "author": {"date": "2026-12-11T13:26:00Z"}},
        },
        {"author": None, "commit": {"message": "manual", "author": {"date": "2026-12-11T12:00:00Z"}}},
    ],
}


def test_render_shows_changes_owners_and_people():
    body = dashboard.render(DATA, now=datetime(2026, 12, 11, 15, 0, tzinfo=UTC))
    assert "2026-12-11 15:00 UTC" in body
    assert "| #96 | Homebase as the main thing | @David-Dra | 2026-12-11 13:26 |" in body
    assert "| #104 | Repo polish | @rhaveen-sa | draft |" in body
    assert "| #99 | Hand Picked: scorer | **nobody yet** |" in body
    assert "| #100 | Hand Picked: page | @fdddf |" in body
    assert "#105" not in body  # the dashboard issue does not list itself
    assert "| @David-Dra | 1 | 1 |" in body
    assert "| @unknown | 1 | 0 |" in body  # a commit without a GitHub account still counts
    assert "@David-Dra | Homebase |" in body  # first line of the message only


def test_render_empty_repo():
    body = dashboard.render({"merged": [], "open_prs": [], "issues": [], "commits": []})
    assert "nothing yet" in body and "| | none | |" in body
