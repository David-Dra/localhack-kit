import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import llm
from kit.server import create_app

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt fake-audio"
SPOKEN = b"RIFF\x24\x00\x00\x00WAVEspoken-reply"


@pytest.fixture
def client(cfg):
    make_app(
        cfg.root, "voice-notes", entry="voice", ui="audio", prompts={"system": 'Summarise as {"summary", "actions"}.'}
    )
    return TestClient(create_app(cfg))


def fake_voice(tts_status: int = 200, stt_status: int = 200):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/audio/transcriptions"):
            if stt_status != 200:
                return httpx.Response(
                    stt_status,
                    json={
                        "error": {"message": "Transcription failed: Invalid request", "type": "audio_processing_error"}
                    },
                )
            return httpx.Response(200, json={"text": " Buy milk and call Anna on Friday.\n"})
        if path.endswith("/chat/completions"):
            reply = '```json\n{"summary": "Groceries and a call.", "actions": ["Buy milk", "Call Anna on Friday"]}\n```'
            return httpx.Response(200, json=chat_completion(reply, tokens=40))
        if path.endswith("/audio/speech"):
            if tts_status != 200:
                return httpx.Response(tts_status, json={"error": {"message": "kokoro crashed"}})
            return httpx.Response(200, content=SPOKEN, headers={"content-type": "audio/wav"})
        return httpx.Response(404)

    return handler


def test_audio_pipeline_returns_all_parts(client, lemonade):
    seen = lemonade(fake_voice())
    r = client.post(
        "/api/apps/voice-notes/audio", files={"file": ("note.wav", WAV, "audio/wav")}, data={"prompt": "system"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["transcript"] == "Buy milk and call Anna on Friday."
    assert body["text"] == "Groceries and a call."
    assert body["data"]["actions"] == ["Buy milk", "Call Anna on Friday"]
    assert base64.b64decode(body["audio_b64"]) == SPOKEN
    assert body["model"] == "mac-chat" and body["tokens"] == 40

    paths = [q.url.path.rsplit("/v1", 1)[1] for q in seen]
    assert paths == ["/audio/transcriptions", "/chat/completions", "/audio/speech"]
    assert b"mac-stt" in seen[0].content and b"note.wav" in seen[0].content
    chat = json.loads(seen[1].content)
    assert chat["messages"][-1] == {"role": "user", "content": "Buy milk and call Anna on Friday."}
    speech = json.loads(seen[2].content)
    assert speech["model"] == "mac-tts" and speech["input"] == "Groceries and a call."


def test_tts_failure_keeps_text(client, lemonade):
    lemonade(fake_voice(tts_status=500))
    r = client.post("/api/apps/voice-notes/audio", files={"file": ("note.wav", WAV, "audio/wav")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["audio_b64"] is None
    assert body["text"] == "Groceries and a call."
    assert "kokoro crashed" in body["tts_error"]


def test_non_wav_transcription_failure_explains(client, lemonade):
    lemonade(fake_voice(stt_status=500))
    r = client.post("/api/apps/voice-notes/audio", files={"file": ("note.webm", b"\x1aE\xdf\xa3webm", "audio/webm")})
    assert r.status_code == 400
    assert "WAV" in r.json()["error"]


def test_empty_audio_400(client):
    r = client.post("/api/apps/voice-notes/audio", files={"file": ("note.wav", b"", "audio/wav")})
    assert r.status_code == 400


def test_text_run_works_without_audio(client, lemonade):
    """The playground sends typed text to a voice app: same prompt, no STT/TTS."""
    seen = lemonade(fake_voice())
    r = client.post("/api/apps/voice-notes/run", json={"input": "buy milk"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["actions"][0] == "Buy milk"
    assert [q.url.path.rsplit("/v1", 1)[1] for q in seen] == ["/chat/completions"]


def test_any_app_can_transcribe(client, lemonade, cfg):
    """The page's 🎙 button: speech to text for a text app, nothing else is called."""
    make_app(cfg.root, "helper")
    seen = lemonade(fake_voice())
    r = client.post("/api/apps/helper/transcribe", files={"file": ("question.wav", WAV, "audio/wav")})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "Buy milk and call Anna on Friday."
    assert [q.url.path.rsplit("/v1", 1)[1] for q in seen] == ["/audio/transcriptions"]


def test_speak_reads_an_answer_without_citations_in_the_apps_voice(client, lemonade, cfg):
    make_app(cfg.root, "aid", voice="am_michael")
    seen = lemonade(fake_voice())
    answer = "1. Keep the person **still**. [S23]\n2. Remove rings. [S23, S4]\nSee https://example.org/x"
    r = client.post("/api/apps/aid/speak", json={"text": answer})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "audio/wav" and r.content == SPOKEN
    speech = json.loads(seen[0].content)
    assert speech["input"] == "1. Keep the person still. 2. Remove rings. See"
    assert speech["voice"] == "am_michael" and speech["model"] == "mac-tts"


def test_speak_refuses_nothing_to_say(client, lemonade):
    seen = lemonade(fake_voice())
    r = client.post("/api/apps/voice-notes/speak", json={"text": " [S1] ** "})
    assert r.status_code == 400 and seen == []


@pytest.mark.parametrize(
    "text, limit, expected",
    [
        ("Short. [S1]", 600, "Short."),
        ("First sentence here. Second one is longer than the limit.", 30, "First sentence here."),
        ("Tiny. Then a sentence far longer than the limit.", 30, "Tiny. Then a sentence far…"),  # no 3-word stub
        ("no sentence end anywhere in this long text", 20, "no sentence end…"),
    ],
)
def test_speakable(text, limit, expected):
    from kit.capabilities.voice import speakable

    assert speakable(text, limit) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('Sure! {"a": 1} hope that helps', {"a": 1}),
        ("[1, 2]", {"items": [1, 2]}),
        ("no json here", {"raw": "no json here", "parse_error": True}),
    ],
)
def test_parse_json_lives_in_llm(text, expected):
    assert llm.parse_json(text) == expected
