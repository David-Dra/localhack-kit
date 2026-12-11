"""The every-tool demo (apps/homebase/demo-all.yaml) and its recording route: every tool in skills/ is in the demo,
and /api/homebase/recording serves what scripts/homebase_record_demo.py saved."""

import ast
import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from kit.server import create_app

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "apps" / "homebase"


def skill_tools() -> dict[str, str]:
    """{tool: group} from each skills/*.py `TOOLS = [...]` and `GROUP = "..."`, read without importing the skill."""
    out = {}
    for path in sorted((APP / "skills").glob("*.py")):
        if path.name.startswith("_"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        group, names = path.stem, []
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id == "GROUP" and isinstance(node.value, ast.Constant):
                    group = node.value.value
                if node.targets[0].id == "TOOLS" and isinstance(node.value, ast.List):
                    names = [e.id for e in node.value.elts if isinstance(e, ast.Name)]
        out.update({n: group for n in names})
    return out


def test_the_demo_reaches_every_tool():
    prompts = yaml.safe_load((APP / "demo-all.yaml").read_text(encoding="utf-8"))["prompts"]
    tools = skill_tools()
    assert len(tools) >= 100
    wanted = [t for p in prompts for t in p["tools"]]
    assert not set(wanted) - set(tools), "demo-all.yaml names tools that don't exist"
    assert not set(tools) - set(wanted), f"tools missing from the demo: {sorted(set(tools) - set(wanted))}"
    assert len({p["prompt"] for p in prompts}) == len(prompts), "a prompt is listed twice"


def test_the_demo_is_100_chains_of_at_most_3_groups():
    """100 requests, each a chain of 3+ tool calls; at most 3 groups each, since the router picks 1-3."""
    prompts = yaml.safe_load((APP / "demo-all.yaml").read_text(encoding="utf-8"))["prompts"]
    tools = skill_tools()
    assert len(prompts) == 100
    short = [p["prompt"] for p in prompts if len(p["tools"]) < 3]
    assert not short, f"fewer than 3 tools: {short}"
    wide = [p["prompt"] for p in prompts if len({tools[t] for t in p["tools"]}) > 3]
    assert not wide, f"more than 3 skill groups: {wide}"


def test_the_import_sample_exists():
    """The mailbox the import prompt names is in samples/, so a fresh sandbox has it."""
    assert (APP / "samples" / "imports" / "old-account.mbox").is_file()


@pytest.fixture
def client(cfg, tmp_path):
    d = tmp_path / "apps" / "homebase"
    d.mkdir(parents=True)
    (d / "app.yaml").write_text("title: Homebase\nentry: agent\n")
    return TestClient(create_app(replace(cfg, root=tmp_path))), d


def test_recording_route(client):
    c, d = client
    assert c.get("/api/homebase/recording").json() == {"recorded": None, "runs": []}
    run = {"prompt": "Process my inbox.", "groups": ["intake"], "steps": [{"tool": "process_inbox", "group": "intake"}]}
    (d / "demo-recording.json").write_text(json.dumps({"recorded": "2026-12-11T16:00:00", "runs": [run]}))
    body = c.get("/api/homebase/recording").json()
    assert body["recorded"] == "2026-12-11T16:00:00" and body["runs"] == [run]
    (d / "demo-recording.json").write_text("{broken")
    assert c.get("/api/homebase/recording").json()["runs"] == []
    for value in ([], None):
        (d / "demo-recording.json").write_text(json.dumps(value))
        response = c.get("/api/homebase/recording")
        assert response.status_code == 200
        assert response.json() == {"recorded": None, "runs": []}


def test_routing_capabilities_are_available_in_homebase_tools():
    assert (ROOT / "web" / "routing.html").is_file()
    html = (ROOT / "web" / "homebase.html").read_text(encoding="utf-8")
    assert 'id="panel-tools"' in html
    assert 'id="wall"' in html
    assert 'id="thread"' in html
    assert 'id="routing"' not in html
