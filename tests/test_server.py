import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit.apps import list_apps
from kit.server import create_app


@pytest.fixture
def api(cfg):
    make_app(cfg.root, "study-buddy", prompts={"system": "Study helper. {{input}}", "quiz": "Quiz on {{input}}"})
    return TestClient(create_app(cfg))


def test_list_apps_skips_underscore(cfg):
    make_app(cfg.root, "alpha")
    make_app(cfg.root, "_template")
    (cfg.root / "apps" / "not-an-app").mkdir()  # no app.yaml
    names = [a.name for a in list_apps(cfg.root)]
    assert names == ["alpha"]


def test_apps_endpoint(api):
    body = api.get("/api/apps").json()
    assert [a["name"] for a in body["apps"]] == ["study-buddy"]
    assert body["default"] == "study-buddy"
    one = api.get("/api/apps/study-buddy").json()
    assert one["prompts"] == ["quiz", "system"]
    assert one["entry"] == "chat"


def test_hidden_app_listed_when_it_is_the_default(cfg):
    make_app(cfg.root, "alpha")
    make_app(cfg.root, "_template")
    names = lambda c: [a["name"] for a in TestClient(create_app(c)).get("/api/apps").json()["apps"]]  # noqa: E731
    assert names(cfg) == ["alpha"]
    cfg.app = "_template"  # python -m kit --app _template
    assert names(cfg) == ["alpha", "_template"]


def test_run_chat_returns_text(api, lemonade):
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion("Photosynthesis makes sugar.", tokens=12)))
    r = api.post("/api/apps/study-buddy/run", json={"input": "what is photosynthesis?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["text"] == "Photosynthesis makes sugar."
    assert body["tokens"] == 12
    assert body["model"] == "mac-chat"
    assert set(body) == {
        "text",
        "ms",
        "model",
        "tokens",
        "data",
        "output_tokens",
        "tokens_per_s",
        "cached_tokens",
        "device",
        "backend",
        "ttft_s",
        "decode_tokens_per_s",
        "route",
        "schema",
    }
    assert body["route"] is None  # set only when Lemonade's router picked the model
    assert body["schema"] is None  # set only when the prompt has a prompts/<name>.schema.json
    assert body["output_tokens"] == 11
    sent = json.loads(seen[0].content)["messages"]
    assert sent[0] == {"role": "system", "content": "Study helper. what is photosynthesis?"}
    assert sent[1] == {"role": "user", "content": "what is photosynthesis?"}


def test_app_models_override_profile(cfg, lemonade):
    make_app(cfg.root, "custom", models={"chat": "special-model"})
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion()))
    r = TestClient(create_app(cfg)).post("/api/apps/custom/run", json={"input": "x"})
    assert r.status_code == 200, r.text
    assert json.loads(seen[0].content)["model"] == "special-model"


def test_lemonade_down_gives_503_with_message(api, lemonade):
    def refuse(req):
        raise httpx.ConnectError("refused", request=req)

    lemonade(refuse)
    r = api.post("/api/apps/study-buddy/run", json={"input": "x"})
    assert r.status_code == 503
    assert "Lemonade is not reachable" in r.json()["error"]
    health = api.get("/api/health").json()
    assert health["lemonade"] is False
    assert "Lemonade is not reachable" in health["error"]


def test_health_lists_missing_models(api, lemonade):
    lemonade(lambda req: httpx.Response(200, json={"object": "list", "data": [{"id": "mac-chat", "object": "model"}]}))
    health = api.get("/api/health").json()
    assert health["lemonade"] is True
    assert "mac-chat" not in health["models_missing"]
    assert "mac-vision" in health["models_missing"]


def test_unknown_app_404(api):
    r = api.post("/api/apps/nope/run", json={"input": "x"})
    assert r.status_code == 404
    assert "nope" in r.json()["error"]
    assert api.get("/api/apps/nope").status_code == 404


def test_unknown_prompt_404(api):
    r = api.post("/api/apps/study-buddy/run", json={"input": "x", "prompt": "missing"})
    assert r.status_code == 404
    assert "missing" in r.json()["error"]


def test_index_served(api):
    r = api.get("/")
    assert r.status_code == 200
    assert "<html" in r.text.lower()
    assert "app-select" in r.text  # another app active: the app page


def test_homebase_is_the_start_page(cfg):
    from dataclasses import replace

    client = TestClient(create_app(replace(cfg, app="homebase")))
    r = client.get("/")
    assert r.status_code == 200 and "<title>Inbox · Hand Picked" in r.text
    assert "app-select" in client.get("/index.html").text  # the app page is still one link away
