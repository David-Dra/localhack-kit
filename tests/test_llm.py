import json

import httpx
import pytest

from conftest import chat_completion
from kit import llm


def test_chat_returns_text_and_tokens(cfg, lemonade):
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion("hi", tokens=5)))
    r = llm.chat(cfg, [{"role": "user", "content": "hello"}])
    assert r.text == "hi"
    assert r.tokens == 5
    assert r.model == "mac-chat"
    assert r.ms >= 0
    body = json.loads(seen[0].content)
    assert body["model"] == "mac-chat"
    assert str(seen[0].url) == "http://localhost:13305/api/v1/chat/completions"


def test_chat_reports_output_tokens_and_speed(cfg, lemonade):
    lemonade(lambda req: httpx.Response(200, json=chat_completion("hi", tokens=5)))
    r = llm.chat(cfg, [{"role": "user", "content": "hello"}])
    assert r.output_tokens == 4  # completion_tokens, not the total
    assert r.tokens_per_s is None or r.tokens_per_s > 0  # None only if the fake answered in under 1 ms


def test_speed_is_output_tokens_per_second():
    assert llm.speed(50, 2000) == 25.0
    assert llm.speed(1, 3) == 333.3
    assert llm.speed(None, 1000) is None
    assert llm.speed(0, 1000) is None
    assert llm.speed(10, 0) is None
    assert llm.Result(text="", ms=500, model="m", output_tokens=10).tokens_per_s == 20.0
    assert llm.Result(text="", ms=500, model="m").tokens_per_s is None


def test_role_and_model_override(cfg, lemonade):
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion()))
    llm.chat(cfg, [{"role": "user", "content": "x"}], role="vision")
    llm.chat(cfg, [{"role": "user", "content": "x"}], model="other-model")
    assert json.loads(seen[0].content)["model"] == "mac-vision"
    assert json.loads(seen[1].content)["model"] == "other-model"


def test_connection_refused_raises_lemonade_error(cfg, lemonade):
    def refuse(req):
        raise httpx.ConnectError("connection refused", request=req)

    lemonade(refuse)
    with pytest.raises(llm.LemonadeError) as exc:
        llm.chat(cfg, [{"role": "user", "content": "x"}])
    assert exc.value.status == 503
    assert "Lemonade" in str(exc.value)
    assert cfg.lemonade_url in str(exc.value)


def test_model_not_found_message(cfg, lemonade):
    lemonade(
        lambda req: httpx.Response(
            404,
            json={"error": {"code": "model_not_found", "message": "Model 'mac-chat' was not found."}},
        )
    )
    with pytest.raises(llm.LemonadeError) as exc:
        llm.chat(cfg, [{"role": "user", "content": "x"}])
    assert exc.value.status == 503
    assert "lemonade pull mac-chat" in str(exc.value)


def test_unset_role_model_is_readable(cfg):
    cfg.models["chat"] = ""
    with pytest.raises(llm.LemonadeError) as exc:
        llm.chat(cfg, [{"role": "user", "content": "x"}])
    assert "chat" in str(exc.value) and "profiles/mac.yaml" in str(exc.value)
