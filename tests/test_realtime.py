"""Live captions (kit/realtime.py, /api/realtime): Lemonade's realtime socket found, events translated, audio relayed,
and the socket guarded like the rest of the kit (same origin; the access token in LAN mode)."""

import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from kit import access as access_mod
from kit import realtime
from kit.access import Access
from kit.config import load_config
from kit.server import create_app

HEALTH = {"status": "ok", "websocket_port": 9000}
MODELS = [("mac-stt", ["transcription", "realtime-transcription"]), ("mac-chat", ["chat"])]
SAME_ORIGIN = {"origin": "http://testserver"}


def models_handler(models=MODELS):
    def handler(req: httpx.Request) -> httpx.Response:
        data = [{"id": i, "object": "model", "created": 0, "owned_by": "x", "labels": lb} for i, lb in models]
        return httpx.Response(200, json={"object": "list", "data": data})

    return handler


class FakeLemonadeSocket:
    """Lemonade's realtime socket: says the session is ready, a sentence in progress on the first audio, and
    committed + completed on commit."""

    def __init__(self):
        self.sent: list[dict] = []
        self.events: asyncio.Queue = asyncio.Queue()
        self.url = None
        self.closed = False
        self.audio = b""

    async def send(self, raw: str):
        msg = json.loads(raw)
        self.sent.append(msg)
        kind = msg["type"]
        if kind == "session.update":
            await self.events.put({"type": "session.updated", "session": {"model": msg["session"]["model"]}})
        elif kind == "input_audio_buffer.append":
            first = not self.audio
            self.audio += base64.b64decode(msg["audio"])
            if first:
                await self.events.put({"type": "input_audio_buffer.speech_started"})
                await self.events.put(
                    {"type": "conversation.item.input_audio_transcription.delta", "delta": " The quick\n"}
                )
        elif kind == "input_audio_buffer.commit":
            # A sentence that ended in a pause before the stop must not end the dictation.
            await self.events.put(
                {"type": "conversation.item.input_audio_transcription.completed", "transcript": " The quick fox."}
            )
            await self.events.put({"type": "input_audio_buffer.committed"})
            await self.events.put(
                {"type": "conversation.item.input_audio_transcription.completed", "transcript": " Jumps.\n"}
            )

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.events.get())

    async def close(self):
        self.closed = True


@pytest.fixture
def lemonade_socket(monkeypatch):
    fake = FakeLemonadeSocket()

    async def connect(url, **kwargs):
        fake.url = url
        return fake

    monkeypatch.setattr(realtime, "ws_connect", connect)
    return fake


@pytest.fixture
def ready(lemonade, lemonade_socket):
    lemonade(models_handler(), info={"health": HEALTH})
    return lemonade_socket


# ---------- finding Lemonade's socket ----------
def test_upstream_url_comes_from_health_and_the_stt_model(cfg, lemonade):
    lemonade(models_handler(), info={"health": HEALTH})
    assert realtime.upstream(cfg) == ("ws://localhost:9000/realtime?model=mac-stt", "mac-stt")
    assert realtime.status(cfg) == {"available": True, "model": "mac-stt"}


@pytest.mark.parametrize(
    ("health", "models", "reason"),
    [
        ({}, MODELS, "not answering"),
        ({"status": "ok"}, MODELS, "no realtime WebSocket"),
        (HEALTH, [("mac-chat", ["chat"])], "lemonade pull mac-stt"),
        (HEALTH, [("mac-stt", ["transcription"])], "realtime-transcription"),
    ],
)
def test_unavailable_says_why(cfg, lemonade, health, models, reason):
    lemonade(models_handler(models), info={"health": health})
    status = realtime.status(cfg)
    assert status["available"] is False and reason in status["reason"]


def test_models_without_labels_are_trusted(cfg, lemonade):
    lemonade(models_handler([("mac-stt", None)]), info={"health": HEALTH})
    assert realtime.status(cfg)["available"] is True


def test_without_the_websockets_package(cfg, lemonade, monkeypatch):
    lemonade(models_handler(), info={"health": HEALTH})
    monkeypatch.setattr(realtime, "ws_connect", None)
    assert "websockets" in realtime.status(cfg)["reason"]


def test_translate():
    t = realtime.translate
    assert t({"type": "session.updated", "session": {"model": "m"}}) == {"type": "ready", "model": "m"}
    assert t({"type": "conversation.item.input_audio_transcription.delta", "delta": " a\n b "}) == {
        "type": "partial",
        "text": "a b",
    }
    assert t({"type": "conversation.item.input_audio_transcription.completed", "transcript": "x\n"})["text"] == "x"
    assert t({"type": "error", "error": {"message": "boom"}}) == {"type": "error", "message": "boom"}
    assert t({"type": "error"})["message"]
    assert t({"type": "input_audio_buffer.cleared"}) is None


# ---------- the relay, through the kit's socket ----------
def test_words_come_back_while_audio_streams(root, ready):
    client = TestClient(create_app(load_config(root=root)))
    assert client.get("/api/realtime").json() == {"available": True, "model": "mac-stt"}
    with client.websocket_connect("/api/realtime", headers=SAME_ORIGIN) as ws:
        assert ws.receive_json() == {"type": "ready", "model": "mac-stt"}
        ws.send_bytes(b"\x01\x00" * 1600)
        assert ws.receive_json() == {"type": "speech"}
        assert ws.receive_json() == {"type": "partial", "text": "The quick"}
        ws.send_bytes(b"\x02\x00" * 1600)
        ws.send_text(json.dumps({"type": "stop"}))
        got = [ws.receive_json() for _ in range(3)]
        assert got == [
            {"type": "final", "text": "The quick fox."},
            {"type": "final", "text": "Jumps."},
            {"type": "done"},
        ]
    assert ready.url == "ws://localhost:9000/realtime?model=mac-stt"
    assert [m["type"] for m in ready.sent] == [
        "session.update",
        "input_audio_buffer.append",
        "input_audio_buffer.append",
        "input_audio_buffer.commit",
    ]
    assert ready.audio == b"\x01\x00" * 1600 + b"\x02\x00" * 1600
    assert ready.closed


def test_leaving_mid_sentence_closes_lemonades_socket(root, ready):
    client = TestClient(create_app(load_config(root=root)))
    with client.websocket_connect("/api/realtime", headers=SAME_ORIGIN) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_bytes(b"\x01\x00" * 1600)
        assert ws.receive_json()["type"] == "speech"
    assert ready.closed


def test_bad_audio_frames_end_the_session(root, ready):
    client = TestClient(create_app(load_config(root=root)))
    with client.websocket_connect("/api/realtime", headers=SAME_ORIGIN) as ws:
        ws.receive_json()
        ws.send_bytes(b"\x00" * 3)  # odd length: not PCM16
        assert ws.receive_json() == {"type": "error", "message": "audio frames must be 16 kHz PCM16"}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert realtime.MAX_FRAME_BYTES < 2**20


def test_unavailable_or_unreachable_lemonade_is_an_error_message(root, lemonade, monkeypatch):
    lemonade(models_handler(), info={"health": {"status": "ok"}})
    client = TestClient(create_app(load_config(root=root)))
    with client.websocket_connect("/api/realtime", headers=SAME_ORIGIN) as ws:
        assert "no realtime WebSocket" in ws.receive_json()["message"]

    lemonade(models_handler(), info={"health": HEALTH})

    async def refuse(url, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(realtime, "ws_connect", refuse)
    with client.websocket_connect("/api/realtime", headers=SAME_ORIGIN) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error" and "connection refused" in msg["message"]


# ---------- who may open the socket ----------
def test_another_site_cannot_open_the_socket(root, ready):
    client = TestClient(create_app(load_config(root=root)))
    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect("/api/realtime", headers={"origin": "https://evil.example"}),
    ):
        pass
    assert e.value.code == 1008
    assert ready.url is None  # Lemonade was never contacted


def test_lan_mode_needs_the_access_token(root, ready):
    client = TestClient(create_app(load_config(root=root), access=Access(token="secret", https=False)))
    with pytest.raises(WebSocketDisconnect) as e, client.websocket_connect("/api/realtime", headers=SAME_ORIGIN):
        pass
    assert e.value.code == 1008
    cookie = {**SAME_ORIGIN, "cookie": f"{access_mod.COOKIE}=secret"}
    with client.websocket_connect("/api/realtime", headers=cookie) as ws:
        assert ws.receive_json()["type"] == "ready"


def test_socket_refusal_rules():
    lan = Access(token="t", https=True)
    host = {"host": "kit.local:8000"}
    refuse = access_mod.socket_refusal
    assert refuse(None, "127.0.0.1", {**host, "origin": "http://kit.local:8000"}, {}) is None
    assert "another site" in refuse(None, "127.0.0.1", {**host, "origin": "http://evil.example"}, {})
    assert refuse(None, "192.168.1.5", host, {}) is None  # not LAN mode: only this machine can reach the kit
    assert "access token" in refuse(lan, "192.168.1.5", host, {})
    assert refuse(lan, "192.168.1.5", host, {access_mod.COOKIE: "t"}) is None
    assert refuse(lan, "192.168.1.5", {**host, "authorization": "Bearer t"}, {}) is None
    assert "access token" in refuse(lan, "192.168.1.5", host, {access_mod.COOKIE: "wrong"})
    assert refuse(lan, "::1", host, {}) is None
