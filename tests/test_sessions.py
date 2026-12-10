import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import sessions
from kit.apps import NotFound, load_app
from kit.server import create_app


@pytest.fixture
def app(cfg):
    make_app(cfg.root, "study-buddy")
    return load_app(cfg.root, "study-buddy")


@pytest.fixture
def api(cfg, app):
    return TestClient(create_app(cfg))


def echo_model(req: httpx.Request) -> httpx.Response:
    """Fake Lemonade that answers with the model it was asked for."""
    model = json.loads(req.content)["model"]
    return httpx.Response(200, json=chat_completion(f"answered by {model}", model=model))


def test_create_append_and_list(cfg, app):
    s = sessions.create(cfg, app, model="other-chat")
    assert sessions.ID.match(s["id"]) and s["model"] == "other-chat" and s["messages"] == []
    sessions.append(cfg, app, s["id"], {"input": "  What is\nosmosis?  ", "prompt": "system", "text": "Water moves."})
    sessions.append(cfg, app, s["id"], {"input": "And diffusion?", "prompt": "system", "text": "Particles spread."})

    saved = sessions.get(cfg, app, s["id"])
    assert saved["title"] == "What is osmosis?"  # the first question names it, whitespace folded
    assert [m["text"] for m in saved["messages"]] == ["Water moves.", "Particles spread."]
    assert all("ts" in m for m in saved["messages"])
    [summary] = sessions.summaries(cfg, app)
    assert summary["count"] == 2 and "messages" not in summary
    assert (cfg.root / "runs" / "sessions" / "study-buddy" / f"{s['id']}.json").is_file()


def test_unsaved_session_names_are_not_saved(cfg, app):
    sessions.append(cfg, app, "default", {"input": "hi", "text": "hello"})
    assert sessions.summaries(cfg, app) == []
    assert sessions.model_for(cfg, app, "default") is None


def test_big_values_are_not_stored(cfg, app):
    s = sessions.create(cfg, app)
    sessions.append(cfg, app, s["id"], {"input": "", "transcript": "note", "audio_b64": "A" * 1000, "image": "data:"})
    [m] = sessions.get(cfg, app, s["id"])["messages"]
    assert "audio_b64" not in m and "image" not in m
    assert sessions.get(cfg, app, s["id"])["title"] == "note"


def test_bad_ids_are_not_found(cfg, app):
    for sid in ("../../config", "20261210-001900-zzzz", "missing", "20261210-001900-abcd"):
        with pytest.raises(NotFound):
            sessions.get(cfg, app, sid)


def test_update_only_model_and_title(cfg, app):
    s = sessions.create(cfg, app)
    assert sessions.update(cfg, app, s["id"], {"model": "big-chat"})["model"] == "big-chat"
    assert sessions.update(cfg, app, s["id"], {"model": ""})["model"] is None
    assert sessions.update(cfg, app, s["id"], {"title": "x" * 100})["title"] == "x" * sessions.TITLE_CHARS
    with pytest.raises(ValueError):
        sessions.update(cfg, app, s["id"], {"messages": []})


def test_broken_file_does_not_hide_other_sessions(cfg, app):
    s = sessions.create(cfg, app)
    (sessions.folder(cfg, app) / "20200101-000000-dead.json").write_text("{not json")
    assert [x["id"] for x in sessions.summaries(cfg, app)] == [s["id"]]


def test_run_in_a_session_saves_and_uses_its_model(api, lemonade):
    lemonade(echo_model)
    s = api.post("/api/apps/study-buddy/sessions", json={"model": "picked-chat"}).json()

    r = api.post("/api/apps/study-buddy/run", json={"input": "hello", "session": s["id"]}).json()
    assert r["text"] == "answered by picked-chat"

    # an explicit model in the request still wins
    r = api.post("/api/apps/study-buddy/run", json={"input": "again", "session": s["id"], "model": "x-chat"}).json()
    assert r["text"] == "answered by x-chat"

    # switch the session back to the profile's model
    api.patch(f"/api/apps/study-buddy/sessions/{s['id']}", json={"model": None})
    r = api.post("/api/apps/study-buddy/run", json={"input": "third", "session": s["id"]}).json()
    assert r["text"] == "answered by mac-chat"

    saved = api.get(f"/api/apps/study-buddy/sessions/{s['id']}").json()
    assert [m["input"] for m in saved["messages"]] == ["hello", "again", "third"]
    assert [m["model"] for m in saved["messages"]] == ["picked-chat", "x-chat", "mac-chat"]
    assert saved["title"] == "hello"
    listed = api.get("/api/apps/study-buddy/sessions").json()["sessions"]
    assert [(x["id"], x["count"]) for x in listed] == [(s["id"], 3)]


def test_run_without_a_session_is_not_saved(api, lemonade):
    lemonade(echo_model)
    assert api.post("/api/apps/study-buddy/run", json={"input": "hi"}).status_code == 200
    assert api.get("/api/apps/study-buddy/sessions").json() == {"sessions": []}


def test_voice_run_is_saved_with_its_transcript(cfg, lemonade):
    make_app(cfg.root, "voice-notes", entry="voice", ui="audio")
    api = TestClient(create_app(cfg))

    def fake(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "buy milk"})
        if path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"RIFF....WAVE")
        return echo_model(req)

    lemonade(fake)
    s = api.post("/api/apps/voice-notes/sessions", json={"model": "voice-chat"}).json()
    r = api.post(
        "/api/apps/voice-notes/audio",
        files={"file": ("note.wav", b"RIFF" + b"\0" * 2000, "audio/wav")},
        data={"session": s["id"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "answered by voice-chat"
    [m] = api.get(f"/api/apps/voice-notes/sessions/{s['id']}").json()["messages"]
    assert m["transcript"] == "buy milk" and "audio_b64" not in m


def test_delete_session(api):
    s = api.post("/api/apps/study-buddy/sessions", json={}).json()
    assert api.delete(f"/api/apps/study-buddy/sessions/{s['id']}").json() == {"deleted": s["id"]}
    assert api.get(f"/api/apps/study-buddy/sessions/{s['id']}").status_code == 404
    assert api.delete(f"/api/apps/study-buddy/sessions/{s['id']}").status_code == 404


def test_patch_refuses_unknown_fields(api):
    s = api.post("/api/apps/study-buddy/sessions", json={}).json()
    assert api.patch(f"/api/apps/study-buddy/sessions/{s['id']}", json={"messages": []}).status_code == 400


def test_app_models_lists_models_that_fit(cfg, app, lemonade):
    make_app(cfg.root, "snap", entry="vision", ui="image")
    make_app(cfg.root, "desk", entry="agent")
    models = [
        {"id": "mac-chat", "labels": ["chat", "tool-calling"]},
        {"id": "plain-chat", "labels": ["chat"]},
        {"id": "mac-vision", "labels": ["chat", "vision"]},
        {"id": "mac-embed", "labels": ["embeddings"]},
    ]
    lemonade(
        lambda req: httpx.Response(200, json={"object": "list", "data": [{"object": "model", **m} for m in models]})
    )
    api = TestClient(create_app(cfg))

    chat = api.get("/api/apps/study-buddy/models").json()
    assert chat == {"role": "chat", "default": "mac-chat", "models": ["mac-chat", "mac-vision", "plain-chat"]}
    assert api.get("/api/apps/snap/models").json()["models"] == ["mac-vision"]
    assert api.get("/api/apps/desk/models").json()["models"] == ["mac-chat"]  # agents need tool-calling


def test_app_models_when_lemonade_is_down(api, lemonade):
    def down(req):
        raise httpx.ConnectError("refused")

    lemonade(down)
    r = api.get("/api/apps/study-buddy/models").json()
    assert r["models"] == [] and r["default"] == "mac-chat" and "not reachable" in r["error"]
