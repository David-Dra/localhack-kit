"""Wake word ("Hey Jarvis") for hands-free 🎙, on this machine: openWakeWord's ONNX models run with onnxruntime.

The page streams 16 kHz mono 16-bit PCM over the /api/wake WebSocket while 👂 hands-free is on with the wake word, and
gets {"wake": score} back when the phrase is heard. Only then does the next spoken question get sent.

The models come from openWakeWord's v0.5.1 release, fetched by setup (scripts/fetch_vendor.py wakeword, SHA-256
pinned) into models/openwakeword/. Nothing is downloaded at runtime. The `openwakeword` package itself is not used:
on Linux it requires tflite-runtime (no wheels for current Python) and it imports scipy and scikit-learn. The steps
below are its streaming feature extraction (openwakeword/utils.py AudioFeatures, Apache-2.0):
80 ms of audio -> melspectrogram (32 bins) -> one 96-dim speech embedding per 76 mel frames -> the wake-word model
scores the last 16 embeddings. The pre-trained wake-word models are CC BY-NC-SA 4.0 (non-commercial).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from kit.config import ROOT

MODELS_DIR = ROOT / "models" / "openwakeword"
WAKE_WORD = "hey_jarvis_v0.1"
PHRASE = "Hey Jarvis"
CHUNK = 1280  # 80 ms at 16 kHz: the step the models were trained with
CONTEXT = 160 * 3  # extra samples before each chunk for the melspectrogram window
MEL_FRAMES = 76  # mel frames per embedding
MEL_STEP = 8  # new mel frames per chunk
THRESHOLD = 0.5
DEBOUNCE_S = 2.0  # one phrase is reported once
MAX_MESSAGE = 16000 * 2  # bytes per WebSocket message: 1 s of audio at most


class Missing(Exception):
    pass


def model_files(models_dir: Path | None = None, word: str = WAKE_WORD) -> list[Path]:
    d = models_dir or MODELS_DIR
    return [d / "melspectrogram.onnx", d / "embedding_model.onnx", d / f"{word}.onnx"]


def status(models_dir: Path | None = None) -> dict:
    missing = [p.name for p in model_files(models_dir) if not p.is_file()]
    if missing:
        why = f"wake-word models missing ({', '.join(missing)}): run python scripts/fetch_vendor.py wakeword"
        return {"available": False, "reason": why, "phrase": PHRASE}
    return {"available": True, "phrase": PHRASE}


@dataclass
class Models:
    """The three ONNX sessions. Shared by every connection: onnxruntime sessions may run from several threads."""

    mel: object
    embed: object
    word: object

    def melspectrogram(self, pcm: np.ndarray) -> np.ndarray:
        out = self.mel.run(None, {"input": pcm.astype(np.float32)[None, :]})[0]
        return np.squeeze(out) / 10 + 2  # openWakeWord's transform: closer to Google's speech_embedding input

    def embedding(self, mel_window: np.ndarray) -> np.ndarray:
        x = mel_window.astype(np.float32)[None, :, :, None]
        return self.embed.run(None, {"input_1": x})[0].reshape(-1)

    def score(self, embeddings: np.ndarray) -> float:
        name = self.word.get_inputs()[0].name
        return float(self.word.run(None, {name: embeddings.astype(np.float32)[None, :, :]})[0].reshape(-1)[0])

    @property
    def window(self) -> int:
        return int(self.word.get_inputs()[0].shape[1])  # embeddings the wake-word model reads (16)


@lru_cache(maxsize=2)
def load(models_dir: Path | None = None, word: str = WAKE_WORD) -> Models:
    files = model_files(models_dir, word)
    if missing := [p.name for p in files if not p.is_file()]:
        raise Missing(f"wake-word models missing ({', '.join(missing)}): run python scripts/fetch_vendor.py wakeword")
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.inter_op_num_threads = opts.intra_op_num_threads = 1
    mel, embed, ww = (ort.InferenceSession(str(p), opts, providers=["CPUExecutionProvider"]) for p in files)
    return Models(mel, embed, ww)


@dataclass
class Detector:
    """One listener's stream. feed() takes any number of samples and returns the best score of the chunks it ran."""

    models: Models
    raw: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int16))
    pending: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int16))
    mel: np.ndarray = field(default_factory=lambda: np.ones((MEL_FRAMES, 32), np.float32))
    embeddings: np.ndarray | None = None
    last_wake: float = 0.0

    def __post_init__(self) -> None:
        if self.embeddings is None:
            # openWakeWord starts from the embeddings of 4 s of quiet noise, so the first second isn't read as speech.
            noise = np.random.default_rng(0).integers(-1000, 1000, 16000 * 4).astype(np.int16)
            mel = self.models.melspectrogram(noise)
            starts = range(0, mel.shape[0] - MEL_FRAMES + 1, MEL_STEP)
            self.embeddings = np.stack([self.models.embedding(mel[i : i + MEL_FRAMES]) for i in starts])

    def feed(self, pcm: np.ndarray) -> float:
        self.pending = np.concatenate([self.pending, pcm.astype(np.int16)])
        best = 0.0
        while self.pending.shape[0] >= CHUNK:
            chunk, self.pending = self.pending[:CHUNK], self.pending[CHUNK:]
            best = max(best, self._chunk(chunk))
        return best

    def _chunk(self, chunk: np.ndarray) -> float:
        self.raw = np.concatenate([self.raw, chunk])[-(CHUNK + CONTEXT) :]
        self.mel = np.vstack([self.mel, self.models.melspectrogram(self.raw)])[-10 * 97 :]
        emb = self.models.embedding(self.mel[-MEL_FRAMES:])
        self.embeddings = np.vstack([self.embeddings, emb[None, :]])[-120:]
        return self.models.score(self.embeddings[-self.models.window :])

    def heard(self, pcm: np.ndarray, now: float | None = None) -> float | None:
        """The score when the wake word was just heard (once per DEBOUNCE_S), else None."""
        score = self.feed(pcm)
        now = time.monotonic() if now is None else now
        if score >= THRESHOLD and now - self.last_wake >= DEBOUNCE_S:
            self.last_wake = now
            return score
        return None


async def serve(ws, models_dir: Path | None = None) -> None:
    """The /api/wake socket: binary messages of int16 PCM in, {"wake": score} out. Ends when the page closes it."""
    from fastapi.concurrency import run_in_threadpool
    from starlette.websockets import WebSocketDisconnect

    try:
        detector = Detector(await run_in_threadpool(load, models_dir))
    except Missing as e:
        await ws.send_json({"type": "error", "message": str(e)})
        return
    await ws.send_json({"type": "ready", "phrase": PHRASE})
    try:
        while True:
            data = await ws.receive_bytes()
            if not data or len(data) > MAX_MESSAGE or len(data) % 2:
                await ws.send_json({"type": "error", "message": "send 16 kHz mono 16-bit PCM, up to 1 s per message"})
                continue
            score = await run_in_threadpool(detector.heard, np.frombuffer(data, dtype="<i2"))
            if score is not None:
                await ws.send_json({"type": "wake", "score": round(score, 3), "phrase": PHRASE})
    except WebSocketDisconnect:
        return
