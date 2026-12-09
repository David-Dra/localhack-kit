import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit.apps import RunRequest, load_app
from kit.capabilities import run as run_capability
from kit.server import create_app

PNG = (  # a 1x1 PNG
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def app(cfg):
    make_app(
        cfg.root,
        "snap-sort",
        entry="vision",
        ui="image",
        prompts={"system": 'Describe. Return {"summary": ""}. Note: {{input}}', "receipt": "Receipt JSON. {{input}}"},
    )
    return load_app(cfg.root, "snap-sort")


def test_image_sent_as_data_url(cfg, app, lemonade):
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion('{"summary": "a pixel"}')))
    run_capability(cfg, app, RunRequest(input="tiny", image=PNG))
    body = json.loads(seen[0].content)
    assert body["model"] == "mac-vision"
    content = body["messages"][-1]["content"]
    assert content[0] == {"type": "text", "text": 'Describe. Return {"summary": ""}. Note: tiny'}
    assert content[1] == {"type": "image_url", "image_url": {"url": PNG}}


def test_fenced_json_parsed(cfg, app, lemonade):
    receipt = {"merchant": "Rewe", "items": [{"name": "Milk", "price": 1.19}], "total": 1.19, "summary": "Milk at Rewe"}
    reply = f"Here you go:\n```json\n{json.dumps(receipt)}\n```"
    lemonade(lambda req: httpx.Response(200, json=chat_completion(reply)))
    r = run_capability(cfg, app, RunRequest(image=PNG, prompt="receipt"))
    assert r.data["merchant"] == "Rewe"
    assert r.data["items"][0]["price"] == 1.19
    assert "parse_error" not in r.data
    assert r.text == "Milk at Rewe"


def test_invalid_json_flagged_not_500(cfg, app, lemonade):
    lemonade(lambda req: httpx.Response(200, json=chat_completion("I see a receipt but I am not sure {total: ?")))
    r = TestClient(create_app(cfg)).post("/api/apps/snap-sort/run", json={"image": PNG})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["parse_error"] is True
    assert data["raw"].startswith("I see a receipt")


def test_missing_image_400(cfg, app):
    r = TestClient(create_app(cfg)).post("/api/apps/snap-sort/run", json={"input": "no picture"})
    assert r.status_code == 400
    assert "image required" in r.json()["error"]


def test_non_image_data_url_400(cfg, app):
    with pytest.raises(ValueError, match="image"):
        run_capability(cfg, app, RunRequest(image="data:text/plain;base64,aGk="))
