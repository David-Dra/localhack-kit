"""GET /api/homebase/tools and /api/homebase/feed read apps/homebase from the config root."""

import json
from dataclasses import replace

from fastapi.testclient import TestClient

from kit.server import create_app


def _client(cfg, root):
    return TestClient(create_app(replace(cfg, root=root)))


def test_tools_lists_what_the_agent_loads(cfg, tmp_path):
    """The wall uses the agent's own loader (apps/homebase/tools.py), so it lists exactly the agent's tools."""
    app = tmp_path / "apps" / "homebase"
    app.mkdir(parents=True)
    (app / "tools.py").write_text(
        "def send_email(to: str) -> str:\n"
        '    """Send a mail."""\n'
        '    return "ok"\n'
        "def split_bill(total: float) -> str:\n"
        '    """Split it."""\n'
        '    return "ok"\n'
        'send_email.group = "email"\n'
        'split_bill.group = "money"\n'
        "TOOLS = [split_bill, send_email]\n"
    )
    r = _client(cfg, tmp_path).get("/api/homebase/tools")
    assert r.status_code == 200
    assert r.json()["tools"] == [
        {"name": "send_email", "group": "email", "description": "Send a mail."},
        {"name": "split_bill", "group": "money", "description": "Split it."},
    ]


def test_the_real_app_lists_every_skill_module(cfg):
    """Every skill module loads; one that fails (a dataclass loaded without sys.modules) drops off the wall."""
    from pathlib import Path

    from kit import homebase

    root = Path(__file__).resolve().parent.parent
    groups = {t["group"] for t in homebase.tools(root)}
    modules = {p.stem for p in (root / "apps" / "homebase" / "skills").glob("*.py") if not p.name.startswith("_")}
    assert modules <= groups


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
