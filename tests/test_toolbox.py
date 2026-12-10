import datetime as dt
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent import scripted, tool_call_reply

from conftest import chat_completion, make_app
from kit import toolbox
from kit.apps import RunRequest, load_app
from kit.capabilities import agent, docs


# ---------- plain tools ----------
@pytest.mark.parametrize(
    ("expr", "want"),
    [
        ("0.17 * 2340", "397.8"),
        ("17% of 2340", "397.8"),
        ("2 ^ 10", "1024"),
        ("(12.5 + 7.25) / 3", "6.583333333"),
        ("sqrt(16) + round(2.6)", "7"),
        ("1,250 * 3", "3750"),
        ("10 // 3 + 10 % 3", "4"),
    ],
)
def test_calculate(expr, want):
    assert toolbox.calculate(expr).split(" = ")[1].startswith(want)


@pytest.mark.parametrize(
    ("expr", "msg"),
    [
        ("__import__('os').system('ls')", "not allowed"),
        ("open('x')", "not allowed"),
        ("2 ** 99999", "exponent too large"),
        ("1/0", "division by zero"),
        ("1 +", "could not read"),
        ("x" * 400, "1 to 300"),
        ("True + 1", "not allowed"),
    ],
)
def test_calculate_refuses(expr, msg):
    with pytest.raises(ValueError, match=msg):
        toolbox.calculate(expr)


def test_convert_units():
    assert toolbox.convert_units(10, "mi", "km") == "10 mi = 16.0934 km"
    assert toolbox.convert_units(350, "F", "C").endswith("176.667 C")
    assert toolbox.convert_units(2, "cups", "ml") == "2 cups = 473.176 ml"
    assert toolbox.convert_units(1, "GB", "MB") == "1 GB = 1000 MB"
    assert toolbox.convert_units(100, "km/h", "mph").startswith("100 km/h = 62.13")
    with pytest.raises(ValueError, match="can't convert kg"):
        toolbox.convert_units(1, "kg", "km")
    with pytest.raises(ValueError, match="only temperatures"):
        toolbox.convert_units(1, "C", "kg")
    with pytest.raises(ValueError, match="unknown unit 'furlong'"):
        toolbox.convert_units(1, "furlong", "m")


def test_dates():
    assert toolbox.add_days("2026-12-10", 81) == "2026-12-10 (Thursday) + 81 days = 2027-03-01 (Monday)"
    assert toolbox.add_days("2026-03-01", -1).endswith("2026-02-28 (Saturday)")
    assert "81 days (11.6 weeks)" in toolbox.days_until("2027-03-01", "2026-12-10")
    today = dt.date.today().isoformat()
    assert today in toolbox.add_days("today", 0) and today in toolbox.current_time()
    assert toolbox.days_until(today).startswith(f"from {today}")
    with pytest.raises(ValueError, match="not a date"):
        toolbox.days_until("next tuesday")


def test_every_tool_has_a_schema_the_model_can_read(cfg, monkeypatch):
    from kit import web

    monkeypatch.setenv("LOCALHACK_WEB", "1")  # the web tools exist only with --online
    monkeypatch.setattr(web, "searxng_up", lambda cfg: True)
    monkeypatch.setattr(toolbox.cutout, "available", lambda: True)  # the model is fetched by setup
    monkeypatch.setattr(toolbox.ocr, "available", lambda: True)
    monkeypatch.setattr(toolbox.faces, "available", lambda: True)
    cfg.models["edit"] = "an-edit-model"  # edit_image exists only with an edit model in the profile
    make_app(cfg.root, "alpha")
    ctx = toolbox.Context(cfg, load_app(cfg.root, "alpha"), RunRequest(image="data:image/png;base64,AA"))
    tools = toolbox.BASIC + toolbox.memory_tools(ctx) + toolbox.model_tools(ctx)
    assert {t.__name__ for t in tools} == set(toolbox.CATALOG) - {"search_documents", "mcp"}  # mcp: test_mcp.py
    for fn in tools:
        schema = agent.tool_schema(fn)["function"]
        assert schema["description"], fn.__name__
        for name, prop in schema["parameters"]["properties"].items():
            assert prop.get("description"), f"{fn.__name__}.{name} has no Args: line"


# ---------- memory ----------
def test_remember_and_recall_per_app(cfg):
    make_app(cfg.root, "alpha")
    make_app(cfg.root, "beta")
    a = toolbox.Context(cfg, load_app(cfg.root, "alpha"), RunRequest())
    remember, recall = toolbox.memory_tools(a)
    assert recall() == "no notes saved yet"
    assert remember("Anna is allergic to peanuts") == "remembered: Anna is allergic to peanuts"
    assert remember("  anna is allergic   to PEANUTS ").startswith("already remembered")
    remember("The wifi password is on the fridge")
    assert recall("peanut allergy anna").startswith("- Anna is allergic to peanuts")
    assert "no note matches 'bicycle'" in recall("bicycle")
    with pytest.raises(ValueError, match="under 500"):
        remember("x" * 600)
    # notes are per app
    _, recall_b = toolbox.memory_tools(toolbox.Context(cfg, load_app(cfg.root, "beta"), RunRequest()))
    assert recall_b() == "no notes saved yet"
    assert toolbox.forget(a) == 2 and recall() == "no notes saved yet"


# ---------- which tools ----------
def test_wanted_follows_app_yaml_and_settings(cfg):
    make_app(cfg.root, "plain")
    make_app(cfg.root, "narrow", toolbox=["calculate", "recall"])
    make_app(cfg.root, "off", toolbox="none")
    make_app(cfg.root, "tables", entry="data", ui="table")
    make_app(cfg.root, "typo", toolbox=["calculator"])
    assert toolbox.wanted(cfg, load_app(cfg.root, "plain")) == list(toolbox.CATALOG)
    assert toolbox.wanted(cfg, load_app(cfg.root, "narrow")) == ["calculate", "recall"]
    assert toolbox.wanted(cfg, load_app(cfg.root, "off")) == []
    assert toolbox.wanted(cfg, load_app(cfg.root, "tables")) == []
    with pytest.raises(ValueError, match="unknown tool"):
        toolbox.wanted(cfg, load_app(cfg.root, "typo"))
    (cfg.root / "runs").mkdir()
    (cfg.root / "runs" / "settings.json").write_text(json.dumps({"toolbox_off": ["make_image", "calculate"]}))
    assert toolbox.wanted(cfg, load_app(cfg.root, "narrow")) == ["recall"]
    assert "make_image" not in toolbox.wanted(cfg, load_app(cfg.root, "plain"))


def test_context_tools_only_when_they_apply(cfg, lemonade):
    make_app(cfg.root, "alpha")
    app = load_app(cfg.root, "alpha")
    names = lambda req: {t.__name__ for t in toolbox.tools_for(toolbox.Context(cfg, app, req))}  # noqa: E731
    assert not {"look_at_image", "search_documents"} & names(RunRequest())
    assert "look_at_image" in names(RunRequest(image="data:image/png;base64,AA"))
    assert "look_at_image" not in names(RunRequest(image="https://example.com/x.png"))
    lemonade(lambda r: httpx.Response(200, json={"data": [{"embedding": [1.0, 0.0], "index": 0}]}))
    docs.add_document(cfg, app, "s1", "notes.txt", b"The exam is on Friday in room 4.")
    try:
        assert "search_documents" in names(RunRequest(session="s1"))
        assert "search_documents" not in names(RunRequest(session="other"))
        search = next(t for t in toolbox.tools_for(toolbox.Context(cfg, app, RunRequest(session="s1")))
                      if t.__name__ == "search_documents")  # fmt: skip
        assert search("exam").startswith("[notes.txt] (similarity 1.00)\nThe exam is on Friday")
    finally:
        docs.clear(cfg, app, "s1")


# ---------- a run ----------
def test_run_calls_tools_and_answers(cfg, lemonade):
    make_app(cfg.root, "alpha", prompts={"system": "You are Alpha. {{input}}"})
    seen = lemonade(
        scripted(
            tool_call_reply("calculate", {"expression": "0.17 * 2340"}),
            tool_call_reply("days_until", {"date": "2027-03-01", "start": "2026-12-10"}, "call_2"),
            chat_completion("17% of 2340 is 397.8, and it is 81 days."),
        )
    )
    app = load_app(cfg.root, "alpha")
    r = toolbox.run(cfg, app, RunRequest(input="17% of 2340, and days until March 1?", tools=True))
    assert r.text == "17% of 2340 is 397.8, and it is 81 days."
    assert [s["tool"] for s in r.data["steps"]] == ["calculate", "days_until"]
    assert r.data["steps"][0]["result"] == "0.17 * 2340 = 397.8"
    assert "81 days" in r.data["steps"][1]["result"]
    first = json.loads(seen[0].content)
    system = first["messages"][0]["content"]
    assert system.startswith("You are Alpha.") and "call calculate" in system
    offered = {t["function"]["name"] for t in first["tools"]}
    assert {"calculate", "remember", "make_image"} <= offered and "look_at_image" not in offered
    assert r.data["toolbox"] and "images" not in r.data


def test_run_make_image_and_look_at_image(cfg, lemonade):
    make_app(cfg.root, "snap", entry="vision", ui="image", prompts={"system": "Return JSON. {{input}}"})

    vision_calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if req.url.path.endswith("/images/generations"):
            return httpx.Response(200, json={"created": 0, "data": [{"b64_json": "UE5H"}]})
        if body["model"] == "mac-vision":
            vision_calls.append(body)
            return httpx.Response(200, json=chat_completion("A receipt: coffee 3.50, cake 4.20", model="mac-vision"))
        step = sum(1 for m in body["messages"] if m["role"] == "tool")
        replies = [
            tool_call_reply("look_at_image", {"question": "items and prices?"}),
            tool_call_reply("make_image", {"description": "a coffee cup"}, "call_2"),
            chat_completion("Coffee 3.50 and cake 4.20. I drew you a cup."),
        ]
        return httpx.Response(200, json=replies[min(step, 2)])

    lemonade(handler)
    app = load_app(cfg.root, "snap")
    r = toolbox.run(cfg, app, RunRequest(input="what did I buy?", image="data:image/png;base64,AA", tools=True,
                                         model="mac-vision"))  # fmt: skip
    assert r.text.startswith("Coffee 3.50") and r.model == "mac-chat"  # a chat model drives
    assert r.data["images"] == ["UE5H"]
    assert vision_calls[0]["messages"][0]["content"][1]["image_url"]["url"] == "data:image/png;base64,AA"
    assert [s["tool"] for s in r.data["steps"]] == ["look_at_image", "make_image"]


def test_run_refuses_when_tools_are_off(cfg):
    make_app(cfg.root, "off", toolbox="none")
    with pytest.raises(ValueError, match="tools are off"):
        toolbox.run(cfg, load_app(cfg.root, "off"), RunRequest(input="hi", tools=True))


# ---------- API ----------
@pytest.fixture
def client(cfg):
    from kit.server import create_app

    return TestClient(create_app(cfg))


def test_api_run_with_tools_and_info(cfg, client, lemonade):
    make_app(cfg.root, "alpha")
    lemonade(scripted(tool_call_reply("remember", {"note": "Bo likes tea"}), chat_completion("Noted.")))
    r = client.post("/api/apps/alpha/run", json={"input": "remember Bo likes tea", "tools": True})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["steps"][0]["result"] == "remembered: Bo likes tea"
    info = client.get("/api/apps/alpha/toolbox").json()
    assert info["available"] and info["notes"] == ["Bo likes tea"]
    assert {t["name"] for t in info["tools"]} == set(toolbox.CATALOG)
    assert client.delete("/api/apps/alpha/memory").json() == {"deleted": 1}
    assert client.get("/api/apps/alpha/toolbox").json()["notes"] == []


def test_settings_turn_tools_off(cfg, client):
    make_app(cfg.root, "alpha")
    r = client.put("/api/settings", json={"toolbox": {"make_image": False, "calculate": False}})
    assert r.status_code == 200, r.text
    view = {t["name"]: t["on"] for t in r.json()["toolbox"]}
    assert view["make_image"] is False and view["calculate"] is False and view["recall"] is True
    client.put("/api/settings", json={"toolbox": {"calculate": True}})
    assert json.loads((cfg.root / "runs" / "settings.json").read_text())["toolbox_off"] == ["make_image"]
    names = {t["name"] for t in client.get("/api/apps/alpha/toolbox").json()["tools"]}
    assert "make_image" not in names and "calculate" in names
    assert client.put("/api/settings", json={"toolbox": {"nope": True}}).status_code == 400
    assert client.put("/api/settings", json={"toolbox": {"calculate": "yes"}}).status_code == 400
