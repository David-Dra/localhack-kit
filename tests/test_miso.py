import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit.server import create_app


@pytest.fixture
def miso(cfg):
    app = make_app(
        cfg.root,
        "homebase",
        entry="agent",
        tool_routing=True,
        agent_backend="openai",
        prompts={"system": "Help with {{input}}", "_route": "{{groups}}\n{{input}}"},
    )
    (app / "tools.py").write_text(
        "def pack() -> str:\n"
        "    return 'packed'\n"
        "def calendar() -> str:\n"
        "    return 'calendar'\n"
        "pack.group = 'travel'\n"
        "calendar.group = 'calendar'\n"
        "TOOLS = [pack, calendar]\n"
    )
    return TestClient(create_app(cfg))


def load_error(code="model_load_error", status=500):
    return httpx.Response(status, json={"error": {"code": code, "message": "Could not run model"}})


def catalog(*models):
    return httpx.Response(200, json={"data": list(models)})


CPU = {"model_name": "cpu-ready", "device": "cpu", "recipe": "llamacpp", "type": "llm"}
CPU_MODEL = {"id": "cpu-ready", "recipe": "llamacpp", "downloaded": True, "labels": ["chat", "tool-calling"]}


def test_miso_retry_preserves_task_and_reports_device(miso, lemonade):
    def handler(request):
        if request.method == "GET":
            return catalog(CPU_MODEL)
        body = json.loads(request.content)
        if body["model"] == "mac-chat":
            return load_error()
        assert body["model"] == "cpu-ready"
        answer = '{"groups":["travel"]}' if "response_format" in body else "Pack a raincoat."
        return httpx.Response(200, json=chat_completion(answer, model="cpu-ready"))

    seen = lemonade(handler, info={"health": {"all_models_loaded": [CPU]}})
    task = {"input": "Pack for Lisbon"}
    failed = miso.post("/api/miso/run", json=task)
    assert failed.status_code == 503
    target = failed.json()["retry"]
    assert target == {"model": "cpu-ready", "device": "CPU"}
    assert len([r for r in seen if r.method == "POST"]) == 1

    result = miso.post("/api/miso/run", json={**task, "retry": target})
    assert result.status_code == 200
    assert (result.json()["text"], result.json()["model"], result.json()["device"]) == (
        "Pack a raincoat.",
        "cpu-ready",
        "CPU",
    )
    posts = [json.loads(r.content) for r in seen if r.method == "POST"]
    assert [body["model"] for body in posts] == ["mac-chat", "cpu-ready", "cpu-ready"]
    assert posts[-1]["messages"][-1]["content"] == task["input"]
    assert all(r.url.path.endswith(("/models", "/chat/completions")) for r in seen)


def test_miso_rechecks_the_offered_device_before_retry(miso, lemonade):
    seen = lemonade(lambda req: catalog(CPU_MODEL), info={"health": {"all_models_loaded": [{**CPU, "device": "gpu"}]}})
    target = {"model": "cpu-ready", "device": "CPU"}
    result = miso.post("/api/miso/run", json={"input": "Pack for Lisbon", "retry": target})
    assert result.status_code == 409
    assert "retry" not in result.json()
    assert all(r.method == "GET" for r in seen)


def test_miso_only_offers_compatible_resident_models(miso, lemonade):
    rows = [CPU, {**CPU, "model_name": "cloud", "recipe": "cloud"}]
    models = [{**CPU_MODEL, "labels": ["chat"]}, {**CPU_MODEL, "id": "cloud", "recipe": "cloud"}]
    lemonade(
        lambda req: catalog(*models) if req.method == "GET" else load_error(),
        info={"health": {"all_models_loaded": rows}},
    )
    failure = miso.post("/api/miso/run", json={"input": "Pack for Lisbon"})
    assert failure.status_code == 503
    assert "retry" not in failure.json()


@pytest.mark.parametrize("phase", ["context error", "agent started"])
def test_miso_does_not_suggest_replay_for_unrelated_or_late_errors(miso, lemonade, phase):
    def handler(request):
        body = json.loads(request.content)
        if phase == "context error":
            return load_error("context_length_exceeded", 400)
        if "response_format" in body:
            return httpx.Response(200, json=chat_completion('{"groups":["travel"]}'))
        return load_error()

    seen = lemonade(handler, info={"health": {"all_models_loaded": [CPU]}})
    failure = miso.post("/api/miso/run", json={"input": "Pack for Lisbon"})
    assert failure.status_code == 503
    assert "retry" not in failure.json()
    assert all(r.method == "POST" for r in seen)


def test_miso_leaves_device_unconfirmed_when_placement_disappears(miso, lemonade):
    health = {"all_models_loaded": [CPU]}

    def handler(request):
        if request.method == "GET":
            return catalog(CPU_MODEL)
        if "response_format" in json.loads(request.content):
            return httpx.Response(200, json=chat_completion('{"groups":["travel"]}', model="cpu-ready"))
        health["all_models_loaded"].clear()
        return httpx.Response(200, json=chat_completion("Pack a raincoat.", model="cpu-ready"))

    lemonade(handler, info={"health": health})
    result = miso.post(
        "/api/miso/run", json={"input": "Pack for Lisbon", "retry": {"model": "cpu-ready", "device": "CPU"}}
    )
    assert result.status_code == 200
    assert result.json()["device"] is None
