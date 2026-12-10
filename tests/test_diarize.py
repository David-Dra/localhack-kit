"""kit/diarize.py and the voice pipeline's speaker turns: WAV reading, merging and the pipeline with a fake diarizer and
fake Lemonade; and, when setup has fetched the models (models/diarize/), the real two-voice sample of meeting-minutes.
"""

import json
import struct
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import diarize
from kit.capabilities import voice
from kit.server import create_app

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "models" / "diarize"
SAMPLE = ROOT / "apps" / "meeting-minutes" / "samples" / "standup.wav"


def wav(samples: np.ndarray, rate: int = 16000, channels: int = 1, kind: int = 1) -> bytes:
    """A WAV file: kind 1 = 16-bit PCM, 3 = 32-bit float."""
    if kind == 1:
        body, bits = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), 16
    else:
        body, bits = samples.astype("<f4").tobytes(), 32
    block = channels * bits // 8
    fmt = struct.pack("<HHIIHH", kind, channels, rate, rate * block, block, bits)
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"LIST" + struct.pack("<I", 3) + b"abc\x00"  # odd chunk
    chunks += b"data" + struct.pack("<I", len(body)) + body
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


# ---------- pieces ----------
def test_read_wav_makes_16k_mono_from_any_rate_channels_and_encoding():
    tone = np.sin(np.linspace(0, 200 * np.pi, 44100)).astype(np.float32) * 0.5  # 1 s at 44.1 kHz
    stereo = np.stack([tone, tone], axis=1).reshape(-1)
    for data in (wav(stereo, 44100, channels=2), wav(tone, 44100, kind=3)):
        x = diarize.read_wav(data)
        assert x.dtype == np.float32 and abs(len(x) - 16000) <= 1 and abs(float(np.abs(x).max()) - 0.5) < 0.01
    back = diarize.read_wav(diarize.to_wav(np.full(800, 0.25, np.float32)))
    assert len(back) == 800 and np.allclose(back, 0.25, atol=1e-4)


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"ID3 an mp3", "not a WAV file"),
        (b"RIFF\x04\x00\x00\x00WAVE", "no fmt or data chunk"),
        (
            b"RIFF\x2c\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
            + struct.pack("<HHIIHH", 1, 1, 8000, 8000, 1, 8)
            + b"data\x04\x00\x00\x00\x80\x80\x80\x80",
            "unsupported WAV encoding",
        ),
    ],
)
def test_read_wav_errors_say_what_to_do(data, error):
    with pytest.raises(ValueError, match=error):
        diarize.read_wav(data)


def test_merge_joins_a_speakers_pieces_and_numbers_speakers_by_first_words():
    turns = [diarize.Turn(3, 5.0, 7.0), diarize.Turn(1, 0.0, 2.0), diarize.Turn(1, 2.5, 4.0), diarize.Turn(1, 9.5, 11)]
    assert [(t.speaker, t.start, t.end) for t in diarize.merge(turns)] == [(0, 0.0, 4.0), (1, 5.0, 7.0), (0, 9.5, 11)]


def test_cut_and_stamp():
    x = np.arange(16000 * 10, dtype=np.float32)
    piece = diarize.cut(x, diarize.Turn(0, 2.0, 3.0), pad=0.5)
    assert piece[0] == 16000 * 1.5 and len(piece) == 16000 * 2
    assert diarize.stamp(65) == "1:05" and diarize.stamp(3725) == "1:02:05"


@pytest.mark.parametrize(("value", "want"), [(None, None), (False, None), ("auto", 0), (True, 0), (3, 3), ("2", 2)])
def test_speakers_option(cfg, value, want):
    from kit.apps import load_app

    make_app(cfg.root, "m", entry="voice", ui="audio", **({} if value is None else {"speakers": value}))
    assert voice.speakers_wanted(load_app(cfg.root, "m")) == want


def test_speakers_option_errors(cfg):
    from kit.apps import load_app

    make_app(cfg.root, "m", entry="voice", ui="audio", speakers="lots")
    with pytest.raises(ValueError, match="auto or a number"):
        voice.speakers_wanted(load_app(cfg.root, "m"))


# ---------- the pipeline, with a fake diarizer ----------
SAID = ["We ship in March.", "Tests fail on two cards.", "Fix them by Friday."]


def fake_lemonade(seen_turns: list):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/audio/transcriptions"):
            seen_turns.append(req.content)
            return httpx.Response(200, json={"text": SAID[(len(seen_turns) - 1) % len(SAID)]})
        if req.url.path.endswith("/chat/completions"):
            reply = {"summary": "March stays.", "decisions": ["Ship in March"], "actions": [], "open_questions": []}
            return httpx.Response(200, json=chat_completion(json.dumps(reply)))
        if req.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"RIFFspoken", headers={"content-type": "audio/wav"})
        return httpx.Response(404)

    return handler


@pytest.fixture
def meeting(cfg):
    make_app(cfg.root, "minutes", entry="voice", ui="audio", speakers="auto", prompts={"system": "Minutes."})
    samples = cfg.root / "apps" / "minutes" / "samples"
    samples.mkdir()
    (samples / "standup.wav").write_bytes(wav(np.zeros(16000)))
    return TestClient(create_app(cfg))


def fake_diarizer(monkeypatch, turns):
    monkeypatch.setattr(diarize, "available", lambda: True)
    monkeypatch.setattr(diarize, "diarize", lambda samples, speakers=0: ([diarize.Turn(*t) for t in turns], 12))


def test_turns_are_transcribed_one_by_one_and_labelled(meeting, lemonade, monkeypatch):
    fake_diarizer(monkeypatch, [(0, 0.0, 2.0), (1, 2.5, 4.0), (0, 4.2, 4.5), (0, 5.0, 7.0)])  # 0.3 s: skipped
    calls = []
    seen = lemonade(fake_lemonade(calls))
    r = meeting.post("/api/apps/minutes/audio", files={"file": ("m.wav", wav(np.zeros(16000 * 8)), "audio/wav")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(t["speaker"], t["text"]) for t in body["turns"]] == [(0, SAID[0]), (1, SAID[1]), (0, SAID[2])]
    assert body["transcript"].splitlines() == [
        "Speaker 1 (0:00): We ship in March.",
        "Speaker 2 (0:02): Tests fail on two cards.",
        "Speaker 1 (0:05): Fix them by Friday.",
    ]
    assert len(calls) == 3 and all(b"RIFF" in c for c in calls)  # each turn sent to Whisper as its own WAV
    chat = json.loads(next(q.content for q in seen if q.url.path.endswith("/chat/completions")))
    assert chat["messages"][-1]["content"] == body["transcript"]
    assert body["data"]["decisions"] == ["Ship in March"]


def test_one_voice_or_no_models_falls_back_to_one_transcript(meeting, lemonade, monkeypatch):
    calls = []
    lemonade(fake_lemonade(calls))
    audio = {"file": ("m.wav", wav(np.zeros(16000)), "audio/wav")}
    body = meeting.post("/api/apps/minutes/audio", files=audio).json()
    assert "turns" not in body and "fetch_vendor.py diarize" in body["diarize_note"]
    assert body["transcript"] == SAID[0]
    fake_diarizer(monkeypatch, [(0, 0.0, 3.0), (0, 3.5, 6.0)])
    body = meeting.post("/api/apps/minutes/audio", files=audio).json()
    assert "turns" not in body and body["diarize_note"].startswith("one voice heard")


def test_audio_samples_are_listed_and_served_by_name_only(meeting):
    assert meeting.get("/api/apps/minutes/audio-samples").json() == {"samples": ["standup.wav"]}
    r = meeting.get("/api/apps/minutes/audio-samples/standup.wav")
    assert r.status_code == 200 and r.content.startswith(b"RIFF") and r.headers["content-type"] == "audio/wav"
    assert meeting.get("/api/apps/minutes/audio-samples/..%2Fapp.yaml").status_code == 404
    assert meeting.get("/api/apps/minutes/audio-samples/app.yaml").status_code == 404


def test_the_meeting_minutes_app_ships_a_sample_and_asks_for_speakers():
    from kit.apps import load_app

    app = load_app(ROOT, "meeting-minutes")
    assert voice.speakers_wanted(app) == 0 and voice.samples(app) == ["standup.wav"]
    assert len(diarize.read_wav(SAMPLE.read_bytes())) / diarize.RATE > 25


# ---------- the real models (only when setup fetched them) ----------
@pytest.mark.skipif(not (REAL / diarize.SEGMENTATION).is_file(), reason="diarize models not fetched")
def test_real_models_find_the_two_voices_of_the_sample(monkeypatch):
    monkeypatch.setattr(diarize, "DIR", REAL)
    diarize._diarizer.cache_clear()
    turns, _ = diarize.diarize(diarize.read_wav(SAMPLE.read_bytes()))
    truth = [(0, 0.0, 5.33), (1, 5.92, 12.75), (0, 13.35, 17.9), (1, 18.5, 24.7), (0, 25.3, 30.43)]  # kokoro lines
    assert [t.speaker for t in turns] == [s for s, _, _ in truth]
    for t, (_, start, end) in zip(turns, truth, strict=True):
        assert abs(t.start - start) < 0.6 and abs(t.end - end) < 0.6
    assert diarize.diarize(diarize.read_wav(SAMPLE.read_bytes()), speakers=2)[0][1].speaker == 1
