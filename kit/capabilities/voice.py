"""voice: speech in (Whisper), the app's prompt over the transcript, speech out (kokoro).

With `speakers: auto` (or a number) in app.yaml, the recording is first split by speaker on this machine
(kit/diarize.py) and each turn transcribed on its own, so the prompt sees "Speaker 1 (0:05): ..." lines.

Lemonade's whisper.cpp backend on macOS accepts WAV only (webm/m4a give HTTP 500), so the page records with
MediaRecorder and converts to 16 kHz mono WAV in the browser before upload.
"""

from __future__ import annotations

import base64
import re
import time

import openai

from kit import diarize, llm
from kit.apps import AppSpec, NotFound, RunRequest
from kit.capabilities.vision import with_summary
from kit.config import Config
from kit.prompts import render, schema

DEFAULT_VOICE = "af_heart"  # kokoro voice; an app can set `voice:` in app.yaml
MAX_TTS_CHARS = 600  # long replies take long to speak; the full text is still on screen
MIN_TURN_SECONDS = 0.5  # shorter speaker turns are not transcribed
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


def samples(app: AppSpec) -> list[str]:
    """apps/<name>/samples/*.wav: recordings the page offers as ▶ Try the sample."""
    folder = app.dir / "samples"
    return sorted(p.name for p in folder.glob("*.wav") if p.is_file()) if folder.is_dir() else []


def sample_path(app: AppSpec, name: str):
    if name not in samples(app):  # only listed names: no paths
        raise NotFound(f"no sample recording '{name}' in app '{app.name}'")
    return app.dir / "samples" / name


def speakers_wanted(app: AppSpec) -> int | None:
    """app.yaml `speakers:` → None (no diarization), 0 (find out how many: `auto` or `true`) or how many people."""
    value = app.options.get("speakers")
    if value in (None, False, "no", "off"):
        return None
    if value in (True, "auto"):
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{app.name}/app.yaml speakers: must be auto or a number of people") from None
    if not 1 <= n <= 20:
        raise ValueError(f"{app.name}/app.yaml speakers: {n} is not between 1 and 20")
    return n


def who_said_what(cfg: Config, audio: bytes, filename: str, speakers: int = 0) -> tuple[list[dict] | None, str | None]:
    """([{speaker, start, end, text}], None), or (None, why) when there is nothing to split by speaker: the models
    aren't installed, the audio isn't WAV, or one voice was heard. Each turn is transcribed on its own."""
    if not diarize.available():
        return None, diarize.MISSING
    try:
        samples = diarize.read_wav(audio)
    except ValueError as e:
        return None, f"no speaker labels: {e}"
    found, ms = diarize.diarize(samples, speakers)
    if len({t.speaker for t in found}) < 2 and speakers != 1:
        return None, f"one voice heard ({ms} ms), so no speaker labels"
    turns = []
    for t in found:
        if t.end - t.start < MIN_TURN_SECONDS:
            continue  # Whisper makes up words ("Thank you.") for a blip this short
        text = transcribe(cfg, diarize.to_wav(diarize.cut(samples, t)), f"turn-{len(turns) + 1}.wav")
        if text:
            turns.append({"speaker": t.speaker, "start": t.start, "end": t.end, "text": text})
    return turns or None, None if turns else "no speech recognised in the speaker turns"


def pipeline(
    cfg: Config, app: AppSpec, audio: bytes, filename: str, prompt: str = "system", model: str | None = None
) -> dict:
    """transcribe -> run -> speak. A TTS failure keeps the text (audio_b64=None, tts_error=message)."""
    if prompt not in app.prompts:
        raise NotFound(f"prompt '{prompt}' not found in app '{app.name}' (prompts: {', '.join(app.prompts)})")
    t0 = time.perf_counter()
    turns, diarize_note = None, None
    if speakers_wanted(app) is not None:
        turns, diarize_note = who_said_what(cfg, audio, filename, speakers_wanted(app))
    if turns:
        transcript = "\n".join(f"Speaker {t['speaker'] + 1} ({diarize.stamp(t['start'])}): {t['text']}" for t in turns)
    else:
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
        **({"turns": turns} if turns else {}),
        **({"diarize_note": diarize_note} if diarize_note else {}),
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
