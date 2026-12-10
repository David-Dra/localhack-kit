"""kit/wake.py: the wake-word stream and the /api/wake socket. The ONNX models are faked (shapes as the real ones)."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from kit import wake


class Input:
    def __init__(self, name, shape):
        self.name, self.shape = name, shape


class FakeSession:
    """Stands in for an onnxruntime session. `fn` maps the input array to the output array."""

    def __init__(self, name, shape, fn):
        self._input = Input(name, shape)
        self.fn = fn
        self.calls = []

    def get_inputs(self):
        return [self._input]

    def run(self, _outputs, feeds):
        x = feeds[self._input.name]
        self.calls.append(x.shape)
        return [self.fn(x)]


def fake_models(loud_at: float = 1000.0) -> wake.Models:
    """The melspectrogram encodes loudness; the wake-word model 'hears' the phrase when recent audio is loud."""

    def mel(x):  # (1, n) -> (frames, 1, ?, 32)
        frames = max(1, (x.shape[1] - 400) // 160 + 1)
        level = np.abs(x).mean() / loud_at
        return np.full((frames, 1, 1, 32), level, np.float32)

    def embed(x):  # (b, 76, 32, 1) -> (b, 1, 1, 96)
        return np.full((x.shape[0], 1, 1, 96), x[:, -8:].mean(), np.float32)

    def word(x):  # (1, 16, 96) -> (1, 1)
        return np.array([[1.0 if x[0, -1].mean() > 2.1 else 0.0]], np.float32)  # loud: level/10 + 2 = 2.3

    return wake.Models(
        FakeSession("input", ["batch", "samples"], mel),
        FakeSession("input_1", ["b", 76, 32, 1], embed),
        FakeSession("x.1", [1, 16, 96], word),
    )


def test_status_names_the_missing_models(tmp_path):
    s = wake.status(tmp_path)
    assert s["available"] is False and "fetch_vendor.py wakeword" in s["reason"] and s["phrase"] == "Hey Jarvis"
    for p in wake.model_files(tmp_path):
        p.write_bytes(b"x")
    assert wake.status(tmp_path) == {"available": True, "phrase": "Hey Jarvis"}
    with pytest.raises(wake.Missing):
        wake.load(tmp_path / "nowhere")


def test_detector_runs_one_step_per_80_ms():
    d = wake.Detector(fake_models())
    assert d.embeddings.shape == (41, 96)  # 4 s of noise, 76-frame windows every 8 frames, as openWakeWord starts
    word = d.models.word
    d.feed(np.zeros(1000, np.int16))
    assert word.calls == []  # less than one 80 ms chunk: nothing to score yet
    d.feed(np.zeros(1000, np.int16))
    assert len(word.calls) == 1 and word.calls[0] == (1, 16, 96)
    assert d.pending.shape[0] == 2000 - 1280
    assert d.models.mel.calls[-1] == (1, 1280)  # the first chunk has no earlier samples for context
    d.feed(np.zeros(1280, np.int16))
    assert d.models.mel.calls[-1] == (1, 1280 + 480)  # later ones read 30 ms of the previous chunk too


def test_heard_once_per_phrase():
    d = wake.Detector(fake_models())
    quiet, loud = np.zeros(1280 * 3, np.int16), np.full(1280 * 3, 3000, np.int16)
    assert d.heard(quiet, now=10.0) is None
    assert d.heard(loud, now=11.0) == 1.0
    assert d.heard(loud, now=11.5) is None  # still the same phrase (debounce)
    assert d.heard(loud, now=11.0 + wake.DEBOUNCE_S) == 1.0


def test_socket(cfg, monkeypatch, tmp_path):
    from kit.server import create_app

    client = TestClient(create_app(cfg))
    monkeypatch.setattr(wake, "MODELS_DIR", tmp_path)
    assert client.get("/api/wake").json()["available"] is False
    with client.websocket_connect("/api/wake") as ws:
        m = ws.receive_json()
        assert m["type"] == "error" and "fetch_vendor.py wakeword" in m["message"]

    monkeypatch.setattr(wake, "load", lambda models_dir=None, word=None: fake_models())
    with client.websocket_connect("/api/wake") as ws:
        assert ws.receive_json() == {"type": "ready", "phrase": "Hey Jarvis"}
        ws.send_bytes(b"\x00")  # odd length: not 16-bit PCM
        assert ws.receive_json()["type"] == "error"
        ws.send_bytes(np.full(1280 * 4, 3000, "<i2").tobytes())
        assert ws.receive_json() == {"type": "wake", "score": 1.0, "phrase": "Hey Jarvis"}


def test_socket_refuses_other_sites(cfg):
    from starlette.websockets import WebSocketDisconnect

    from kit.server import create_app

    client = TestClient(create_app(cfg))
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/api/wake", headers={"origin": "https://evil.example"}) as ws,
    ):  # noqa: E501
        ws.receive_json()
