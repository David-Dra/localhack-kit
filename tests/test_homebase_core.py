"""Homebase core: skill loading, sandbox seeding and tool routing (Lemonade is faked)."""

from __future__ import annotations

import importlib.util
import json

import httpx
import pytest

from kit.apps import AppSpec, RunRequest
from kit.capabilities import agent
from tests.conftest import chat_completion, make_app

HOMEBASE = agent.ROOT / "apps" / "homebase"


def _load_homebase_tools_module():
    spec = importlib.util.spec_from_file_location("homebase_tools_test", HOMEBASE / "tools.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_app_files_exist():
    import yaml

    spec = yaml.safe_load((HOMEBASE / "app.yaml").read_text())
    assert spec["entry"] == "agent" and spec["tool_routing"] is True and spec["max_steps"] == 12
    assert "{{input}}" in (HOMEBASE / "prompts" / "system.md").read_text()
    route = (HOMEBASE / "prompts" / "_route.md").read_text()
    assert "{{input}}" in route and "{{groups}}" in route


def test_load_skills_tags_groups_and_skips_broken(tmp_path, monkeypatch):
    mod = _load_homebase_tools_module()
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "__init__.py").write_text("")
    (skills / "_private.py").write_text("raise RuntimeError('never imported')\n")
    (skills / "mail.py").write_text(
        '"""Read and draft emails."""\nGROUP = "mail"\n\n'
        "def draft_reply(to: str) -> str:\n    return to\n\nTOOLS = [draft_reply]\n"
    )
    (skills / "broken.py").write_text("GROUP = 'broken'\nraise ImportError('nope')\n")
    with pytest.warns(UserWarning, match="broken.py"):
        tools = mod.load_skills(skills)
    assert [fn.__name__ for fn in tools] == ["draft_reply"]
    assert tools[0].group == "mail" and tools[0].group_doc == "Read and draft emails."


def test_seed_sandbox_copies_once(tmp_path):
    mod = _load_homebase_tools_module()
    samples, box = tmp_path / "samples", tmp_path / "sandbox"
    (samples / "mail").mkdir(parents=True)
    (samples / "mail" / "a.eml").write_text("Subject: hi\n\nhello\n")
    assert mod.seed_sandbox(box, samples) is True
    assert (box / "mail" / "a.eml").read_text() == "Subject: hi\n\nhello\n"
    (box / "mail" / "a.eml").write_text("changed")
    assert mod.seed_sandbox(box, samples) is False
    assert (box / "mail" / "a.eml").read_text() == "changed"


def _grouped(name: str, group: str | None):
    def fn(x: str = "") -> str:
        return f"{name}:{x}"

    fn.__name__ = name
    if group:
        fn.group = group
        fn.group_doc = f"{group} things"
    return fn


def _routing_app(root, **extra) -> AppSpec:
    from kit.apps import load_app

    make_app(
        root,
        "hb",
        entry="agent",
        prompts={"system": "You help. {{input}}", "_route": "Groups:\n{{groups}}\nRequest: {{input}}"},
        **extra,
    )
    return load_app(root, "hb")


def test_route_tools_keeps_chosen_groups_and_ungrouped(root, cfg, lemonade):
    app = _routing_app(root, tool_routing=True)
    tools = [_grouped("read_mail", "mail"), _grouped("pay", "bills"), _grouped("scan", "photos")]
    tools.append(_grouped("calc", None))
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion(json.dumps({"groups": ["bills", "ghost"]}))))
    kept, step = agent.route_tools(cfg, app, "pay the electricity bill", tools)
    assert [fn.__name__ for fn in kept] == ["pay", "calc"]
    assert step["tool"] == "route" and step["groups"] == ["bills"]
    body = json.loads(seen[0].content)
    assert "- mail: mail things" in body["messages"][0]["content"]
    assert body["response_format"]["json_schema"]["schema"]["properties"]["groups"]["items"]["enum"] == [
        "mail",
        "bills",
        "photos",
    ]


def test_route_tools_off_or_empty_answer_keeps_everything(root, cfg, lemonade):
    tools = [_grouped("read_mail", "mail"), _grouped("pay", "bills")]
    off = _routing_app(root)
    assert agent.route_tools(cfg, off, "x", tools) == (tools, None)

    on = AppSpec(**{**off.__dict__, "options": {**off.options, "tool_routing": True}})
    lemonade(lambda req: httpx.Response(200, json=chat_completion(json.dumps({"groups": []}))))
    kept, step = agent.route_tools(cfg, on, "x", tools)
    assert kept == tools and "kept all groups" in step["result"]


def test_run_records_route_step(root, cfg, lemonade, monkeypatch):
    app = _routing_app(root, tool_routing=True)
    tools = [_grouped("read_mail", "mail"), _grouped("pay", "bills")]
    monkeypatch.setattr(agent, "load_tools", lambda _dir: tools)
    replies = iter([json.dumps({"groups": ["mail"]}), "Done: read your mail."])
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion(next(replies))))
    monkeypatch.setattr(agent, "run_gaia", lambda *a, **k: (_ for _ in ()).throw(ValueError("no gaia")))
    r = agent.run(cfg, app, RunRequest(input="any new mail?"))
    assert r.text == "Done: read your mail."
    assert r.data["steps"][0]["tool"] == "route" and r.data["groups"] == ["mail"]
    sent = [t["function"]["name"] for t in json.loads(seen[1].content)["tools"]]
    assert sent == ["read_mail"]
