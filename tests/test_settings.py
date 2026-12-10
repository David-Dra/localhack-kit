import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import llm
from kit.config import load_config
from kit.server import create_app

MODELS = [
    {"id": "mac-chat", "labels": ["chat", "tool-calling"]},
    {"id": "big-chat", "labels": ["chat"]},
    {"id": "mac-vision", "labels": ["chat", "vision"]},
    {"id": "mac-embed", "labels": ["embeddings"]},
    {"id": "mac-stt", "labels": ["transcription"]},
    {"id": "mac-tts", "labels": ["tts"]},
]


def lemonade_models(req: httpx.Request) -> httpx.Response:
    if req.url.path.endswith("/models"):
        data = [{"id": m["id"], "object": "model", "created": 0, "owned_by": "x", **m} for m in MODELS]
        return httpx.Response(200, json={"object": "list", "data": data})
    return httpx.Response(200, json=chat_completion("ok"))


@pytest.fixture
def api(root, lemonade):
    make_app(root, "notes")
    make_app(root, "aid", voice="am_michael", hands_free=True)
    seen = lemonade(lemonade_models)
    cfg = load_config(root=root)
    client = TestClient(create_app(cfg))
    client.cfg, client.seen = cfg, seen
    return client


def test_the_page_gets_current_values_defaults_and_choices(api):
    s = api.get("/api/settings").json()
    assert s["profile"] == "mac" and s["profiles"] == ["cpu", "mac"]
    roles = {r["role"]: r for r in s["roles"]}
    assert roles["chat"]["model"] == roles["chat"]["default"] == "mac-chat"
    assert roles["chat"]["choices"] == ["big-chat", "mac-chat", "mac-vision"]  # by Lemonade label
    assert roles["embed"]["choices"] == ["mac-embed"] and roles["image"]["choices"] == []
    assert s["thinking"] is False and s["voice"] == "af_heart"
    assert {a["name"]: a["hands_free"] for a in s["apps"]} == {"aid": True, "notes": False}
    assert s["offline"]["on"] is False and s["lemonade"]["url"] == "http://localhost:13305/api/v1"


def test_a_model_change_applies_at_once_and_is_saved(api, root):
    r = api.put("/api/settings", json={"models": {"chat": "big-chat"}})
    assert r.status_code == 200, r.text
    assert api.cfg.models["chat"] == "big-chat"
    api.post("/api/apps/notes/run", json={"input": "hi"})
    assert json.loads(api.seen[-1].content)["model"] == "big-chat"  # the next request uses it, no restart
    assert json.loads((root / "runs" / "settings.json").read_text()) == {"models": {"chat": "big-chat"}}
    assert load_config(root=root).models["chat"] == "big-chat"  # and the next start too

    api.put("/api/settings", json={"models": {"chat": ""}})  # back to the profile's
    assert api.cfg.models["chat"] == "mac-chat"
    assert json.loads((root / "runs" / "settings.json").read_text()) == {"models": {}}


def test_only_downloaded_models_can_be_picked(api, root):
    r = api.put("/api/settings", json={"models": {"chat": "huge-70b"}})
    assert r.status_code == 400 and "not downloaded: huge-70b" in r.json()["error"]
    assert api.cfg.models["chat"] == "mac-chat" and not (root / "runs" / "settings.json").exists()
    assert api.put("/api/settings", json={"models": {"wizard": "mac-chat"}}).status_code == 400


def test_profile_switch_brings_its_defaults_but_keeps_picked_models(api):
    api.put("/api/settings", json={"models": {"vision": "big-chat"}})
    s = api.put("/api/settings", json={"profile": "cpu"}).json()
    assert s["profile"] == "cpu"
    assert api.cfg.models["chat"] == "cpu-chat" and api.cfg.models["vision"] == "big-chat"
    assert api.put("/api/settings", json={"profile": "moon"}).status_code == 400


def test_default_app_thinking_and_voice(api, root):
    s = api.put("/api/settings", json={"app": "aid", "thinking": True, "voice": "bf_emma"}).json()
    assert (s["app"], s["thinking"], s["voice"]) == ("aid", True, "bf_emma")
    assert api.get("/api/apps").json()["default"] == "aid"
    assert llm.thinking_allowed(api.cfg)
    cfg = load_config(root=root)
    assert (cfg.app, cfg.thinking, cfg.voice) == ("aid", True, "bf_emma")
    assert api.put("/api/settings", json={"app": "nope"}).status_code == 400
    assert api.put("/api/settings", json={"voice": "Robot Voice"}).status_code == 400
    assert api.put("/api/settings", json={"thinking": "yes"}).status_code == 400
    assert api.put("/api/settings", json={"lemonade_url": "http://evil"}).status_code == 400  # not changeable


def test_the_settings_voice_is_used_unless_the_app_has_its_own(api):
    api.put("/api/settings", json={"voice": "bf_emma"})
    api.post("/api/apps/notes/speak", json={"text": "Hello."})
    api.post("/api/apps/aid/speak", json={"text": "Hello."})
    api.post("/api/apps/notes/speak", json={"text": "Hello.", "voice": "bm_george"})  # the page's ▶ Try
    assert [json.loads(q.content)["voice"] for q in api.seen[-3:]] == ["bf_emma", "am_michael", "bm_george"]
    assert api.post("/api/apps/notes/speak", json={"text": "x", "voice": "../etc"}).status_code == 400


def test_flags_and_env_still_win_at_start(root, monkeypatch):
    (root / "runs").mkdir()
    (root / "runs" / "settings.json").write_text(json.dumps({"profile": "cpu", "app": "aid", "thinking": True}))
    monkeypatch.setenv("LOCALHACK_THINKING", "0")
    cfg = load_config(root=root, app="notes")
    assert (cfg.profile, cfg.app, cfg.thinking) == ("cpu", "notes", False)
    assert cfg.pinned == {"app": "--app", "thinking": "LOCALHACK_THINKING"}
    assert not llm.thinking_allowed(cfg)


def test_thinking_switch_is_refused_while_the_env_decides(api, monkeypatch):
    api.cfg.pinned["thinking"] = "LOCALHACK_THINKING"
    r = api.put("/api/settings", json={"thinking": True})
    assert r.status_code == 400 and "LOCALHACK_THINKING" in r.json()["error"]


def test_a_broken_or_stale_settings_file_does_not_stop_the_kit(root):
    (root / "runs").mkdir()
    (root / "runs" / "settings.json").write_text("{not json")
    assert load_config(root=root).profile == "mac"
    (root / "runs" / "settings.json").write_text(json.dumps({"profile": "deleted-profile", "models": ["x"]}))
    cfg = load_config(root=root)
    assert cfg.profile == "mac" and cfg.models["chat"] == "mac-chat"


def test_settings_need_the_token_in_lan_mode(root):
    from kit.access import Access

    app = create_app(load_config(root=root), access=Access("t0k", hosts=["10.0.0.2"]))
    phone = TestClient(app, client=("10.0.0.9", 1))
    assert phone.put("/api/settings", json={"thinking": True}).status_code == 401
