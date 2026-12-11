"""GET /api/homebase/tools and /api/homebase/feed read apps/homebase from the config root."""

import json
from dataclasses import replace

from fastapi.testclient import TestClient

from kit.server import create_app


def _client(cfg, root):
    return TestClient(create_app(replace(cfg, root=root)))


def test_tools_reads_skills_and_skips_broken(cfg, tmp_path):
    skills = tmp_path / "apps" / "homebase" / "skills"
    skills.mkdir(parents=True)
    (skills / "email.py").write_text(
        'GROUP = "email"\n'
        'TOOLS = [{"type": "function", "function": {"name": "send_email", "description": "Send a mail"}}]\n'
    )
    (skills / "money.py").write_text('GROUP = "money"\nTOOLS = [{"name": "split_bill", "description": "Split it"}]\n')
    (skills / "broken.py").write_text("this is not python(\n")
    (skills / "_private.py").write_text('GROUP = "x"\nTOOLS = [{"name": "hidden"}]\n')
    r = _client(cfg, tmp_path).get("/api/homebase/tools")
    assert r.status_code == 200
    assert r.json()["tools"] == [
        {"name": "send_email", "group": "email", "description": "Send a mail"},
        {"name": "split_bill", "group": "money", "description": "Split it"},
    ]


def test_tools_empty_without_app(cfg, tmp_path):
    assert _client(cfg, tmp_path).get("/api/homebase/tools").json() == {"tools": []}


def test_feed_newest_first_and_tolerant(cfg, tmp_path):
    sandbox = tmp_path / "apps" / "homebase" / "sandbox"
    sandbox.mkdir(parents=True)
    lines = [json.dumps({"id": "a", "title": "first"}), "not json", "", json.dumps({"id": "b", "title": "second"})]
    (sandbox / "feed.jsonl").write_text("\n".join(lines) + "\n")
    client = _client(cfg, tmp_path)
    assert [c["id"] for c in client.get("/api/homebase/feed").json()["cards"]] == ["b", "a"]
    assert [c["id"] for c in client.get("/api/homebase/feed?limit=1").json()["cards"]] == ["b"]


def test_demo_prompts(cfg, tmp_path):
    app = tmp_path / "apps" / "homebase"
    app.mkdir(parents=True)
    client = _client(cfg, tmp_path)
    assert client.get("/api/homebase/demo").json() == {"prompts": []}
    (app / "demo.yaml").write_text('prompts:\n  - "one"\n  - "two"\n')
    assert client.get("/api/homebase/demo").json() == {"prompts": ["one", "two"]}


def test_feed_empty_when_missing(cfg, tmp_path):
    assert _client(cfg, tmp_path).get("/api/homebase/feed").json() == {"cards": []}
