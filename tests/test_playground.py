import json

import httpx
import pytest
from conftest import chat_completion, make_app
from fastapi.testclient import TestClient

from kit.apps import RunRequest, load_app
from kit.playground import Variant, read_log, run_pair
from kit.server import create_app


@pytest.fixture
def app(cfg):
    make_app(cfg.root, "study-buddy", prompts={"system": "SHORT {{input}}", "quiz": "QUIZ {{input}}"})
    return load_app(cfg.root, "study-buddy")


def echo_system(req: httpx.Request) -> httpx.Response:
    """Answer with the first word of the system prompt, so each side's prompt is visible in its answer."""
    body = json.loads(req.content)
    if body["model"] == "bad-model":
        return httpx.Response(404, json={"error": {"code": "model_not_found", "message": "nope"}})
    first = body["messages"][0]["content"].split()[0]
    return httpx.Response(200, json=chat_completion(f"{first} from {body['model']}", model=body["model"]))


def test_pair_runs_both_and_logs_one_line(cfg, app, lemonade, tmp_path):
    lemonade(echo_system)
    log = tmp_path / "runs" / "log.jsonl"
    out = run_pair(cfg, app, RunRequest(input="cells"), Variant("system"), Variant("quiz", "other-model"), log)
    assert out["a"]["text"] == "SHORT from mac-chat"
    assert out["b"]["text"] == "QUIZ from other-model"
    lines = log.read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["app"] == "study-buddy"
    assert entry["input"] == "cells"
    assert entry["image"] is False
    assert entry["a"]["prompt"] == "system" and entry["a"]["model"] == "mac-chat"
    assert entry["b"]["prompt"] == "quiz" and entry["b"]["model"] == "other-model"
    assert entry["b"]["text"] == "QUIZ from other-model"
    assert {"ms", "tokens"} <= set(entry["a"])
    assert "ts" in entry


def test_one_side_error_keeps_other(cfg, app, lemonade, tmp_path):
    lemonade(echo_system)
    log = tmp_path / "log.jsonl"
    out = run_pair(cfg, app, RunRequest(input="x"), Variant("system", "bad-model"), Variant("system"), log)
    assert "lemonade pull bad-model" in out["a"]["error"]
    assert out["b"]["text"] == "SHORT from mac-chat"
    entry = json.loads(log.read_text())
    assert "error" in entry["a"] and entry["b"]["text"]


def test_unknown_prompt_is_a_side_error(cfg, app, lemonade, tmp_path):
    lemonade(echo_system)
    out = run_pair(cfg, app, RunRequest(input="x"), Variant("missing"), Variant("quiz"), tmp_path / "l.jsonl")
    assert "missing" in out["a"]["error"]
    assert out["b"]["text"].startswith("QUIZ")


def test_log_endpoint_newest_first(cfg, app, lemonade):
    lemonade(echo_system)
    client = TestClient(create_app(cfg))
    for text in ("first", "second", "third"):
        r = client.post(
            "/api/playground",
            json={"app": "study-buddy", "input": text, "a": {"prompt": "system"}, "b": {"prompt": "quiz"}},
        )
        assert r.status_code == 200, r.text
        assert r.json()["a"]["text"] == "SHORT from mac-chat"
    entries = client.get("/api/playground/log?limit=2").json()["entries"]
    assert [e["input"] for e in entries] == ["third", "second"]
    assert (cfg.root / "runs" / "log.jsonl").read_text().count("\n") == 3


def test_read_log_missing_file_is_empty(tmp_path):
    assert read_log(tmp_path / "nope.jsonl") == []


def test_models_endpoint(cfg, lemonade):
    lemonade(lambda req: httpx.Response(200, json={"object": "list", "data": [{"id": "x-model", "object": "model"}]}))
    body = TestClient(create_app(cfg)).get("/api/models").json()
    assert body["available"] == ["x-model"]
    assert body["profile"]["chat"] == "mac-chat"
