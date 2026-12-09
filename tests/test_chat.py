import json

import httpx
import pytest

from conftest import chat_completion, make_app
from kit import llm
from kit.apps import NotFound, RunRequest, load_app
from kit.capabilities import run as run_capability


def test_system_prompt_from_file_and_user_message(cfg, lemonade):
    make_app(cfg.root, "helper", prompts={"system": 'Answer briefly. Example: {"ok": true}. Q: {{input}}'})
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion("Paris.", tokens=7)))
    r = run_capability(cfg, load_app(cfg.root, "helper"), RunRequest(input="capital of France?"))
    body = json.loads(seen[0].content)
    assert body["model"] == "mac-chat"
    assert body["messages"] == [
        {"role": "system", "content": 'Answer briefly. Example: {"ok": true}. Q: capital of France?'},
        {"role": "user", "content": "capital of France?"},
    ]
    assert (r.text, r.tokens, r.model) == ("Paris.", 7, "mac-chat")


def test_app_model_override_and_request_model(cfg, lemonade):
    make_app(cfg.root, "helper", models={"chat": "app-chat"})
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion("hi")))
    app = load_app(cfg.root, "helper")
    run_capability(cfg, app, RunRequest(input="x"))
    run_capability(cfg, app, RunRequest(input="x", model="picked-in-page"))
    assert [json.loads(s.content)["model"] for s in seen] == ["app-chat", "picked-in-page"]


def test_unknown_prompt_is_not_found(cfg):
    make_app(cfg.root, "helper")
    with pytest.raises(NotFound, match="prompt 'nope' not found"):
        run_capability(cfg, load_app(cfg.root, "helper"), RunRequest(input="x", prompt="nope"))


def test_model_not_pulled_names_the_fix(cfg, lemonade):
    make_app(cfg.root, "helper")
    lemonade(lambda req: httpx.Response(404, json={"error": {"message": "nope", "code": "model_not_found"}}))
    with pytest.raises(llm.LemonadeError, match="lemonade pull mac-chat"):
        run_capability(cfg, load_app(cfg.root, "helper"), RunRequest(input="x"))
