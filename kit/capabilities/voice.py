"""voice: speech in (Whisper), the app's prompt over the transcript, speech out (kokoro).

Lemonade's whisper.cpp backend on macOS accepts WAV only (webm/m4a give HTTP 500), so the page records with
MediaRecorder and converts to 16 kHz mono WAV in the browser before upload.
"""

from __future__ import annotations

import base64
import re
import time

import openai

from kit import llm
from kit.apps import AppSpec, NotFound, RunRequest
from kit.capabilities.vision import with_summary
from kit.config import Config
from kit.prompts import render, schema

DEFAULT_VOICE = "af_heart"  # kokoro voice; an app can set `voice:` in app.yaml
MAX_TTS_CHARS = 600  # long replies take long to speak; the full text is still on screen
_CITES = re.compile(r"\s*\[S\d+[^\]]*\]")  # grounded answers cite [S3]; read aloud it is noise
_LINKS = re.compile(r"https?://\S+")
_MARKUP = re.compile(r"[*`#>|]+")


def speakable(text: str, limit: int = MAX_TTS_CHARS) -> str:
    """What to read aloud: no citations, links or markdown, cut at a sentence end before `limit` characters."""
    t = " ".join(_MARKUP.sub("", _LINKS.sub("", _CITES.sub("", text))).split())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0] + "…"


def transcribe(cfg: Config, audio: bytes, filename: str) -> str:
    if not audio:
        raise ValueError("empty audio: record something first")
    name = llm.model_for(cfg, "stt")
    try:
        with llm.calling(cfg, name):
            resp = llm.client(cfg).audio.transcriptions.create(model=name, file=(filename, audio))
    except llm.LemonadeError as e:
        rejected = isinstance(e.__cause__, openai.APIStatusError) and e.__cause__.status_code in (400, 415, 422, 500)
        if rejected and not filename.lower().endswith(".wav"):
            raise ValueError(
                f"Lemonade's Whisper could not read {filename}. Send WAV audio (the kit page converts recordings to "
                f"WAV before upload). Details: {e}"
            ) from e
        raise
    return " ".join((resp.text or "").split())  # Whisper inserts line breaks mid-sentence


VOICE_NAME = re.compile(r"^[a-z]{2}_[a-z]{2,20}$")  # kokoro: af_heart = American English, female, "heart"


def app_voice(app: AppSpec, cfg: Config | None = None) -> str:
    """The app's `voice:` (app.yaml), else the settings page's voice, else DEFAULT_VOICE."""
    return str(app.options.get("voice") or (cfg.voice if cfg else "") or DEFAULT_VOICE)


def speak(cfg: Config, text: str, voice: str = DEFAULT_VOICE) -> bytes:
    if not text.strip():
        raise ValueError("nothing to read aloud")
    name = llm.model_for(cfg, "tts")
    with llm.calling(cfg, name):
        resp = llm.client(cfg).audio.speech.create(model=name, voice=voice, input=text, response_format="wav")
    return resp.read()


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    """Text path (typed input or a transcript): the app's prompt as system, the text as user, JSON parsed."""
    system = render(app.dir, req.prompt, input=req.input)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": req.input}]
    shape = schema(app.dir, req.prompt)  # prompts/<prompt>.schema.json: the answer is held to it
    return with_summary(llm.chat_json(cfg, messages, shape, role="chat", model=req.model), parsed=True)


def pipeline(
    cfg: Config, app: AppSpec, audio: bytes, filename: str, prompt: str = "system", model: str | None = None
) -> dict:
    """transcribe -> run -> speak. A TTS failure keeps the text (audio_b64=None, tts_error=message)."""
    if prompt not in app.prompts:
        raise NotFound(f"prompt '{prompt}' not found in app '{app.name}' (prompts: {', '.join(app.prompts)})")
    t0 = time.perf_counter()
    transcript = transcribe(cfg, audio, filename)
    if not transcript:
        raise ValueError("no speech recognised: try again, closer to the microphone")
    result = run(cfg, app, RunRequest(input=transcript, prompt=prompt, model=model))

    audio_b64, tts_error = None, None
    try:
        wav = speak(cfg, speakable(result.text), voice=app_voice(app, cfg))
        audio_b64 = base64.b64encode(wav).decode("ascii")
    except (llm.LemonadeError, ValueError) as e:
        tts_error = str(e)
    return {
        "transcript": transcript,
        "text": result.text,
        "data": result.data,
        "audio_b64": audio_b64,
        "tts_error": tts_error,
        "ms": int((time.perf_counter() - t0) * 1000),
        "model": result.model,
        "tokens": result.tokens,
        "output_tokens": result.output_tokens,
        "tokens_per_s": result.tokens_per_s,  # the reply's speed alone, not transcription or speech
        "device": result.device,
        "backend": result.backend,
        "ttft_s": result.ttft_s,
        "decode_tokens_per_s": result.decode_tokens_per_s,
    }
