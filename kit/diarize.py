"""Who spoke when: speaker diarization of a recording, on this machine.

sherpa-onnx's offline diarization (k2-fsa, Apache-2.0; vetted, docs/dependencies.md) with two small ONNX models that
setup fetches (scripts/fetch_vendor.py diarize, Hugging Face commits and SHA-256 pinned) into models/diarize/:
  - pyannote segmentation-3.0 (MIT): who is talking in each 10 s window, up to 3 at once;
  - 3D-Speaker ERes2Net, trained on English VoxCeleb (Apache-2.0): a voice fingerprint for each stretch of speech.
Stretches with close fingerprints are clustered into Speaker 1, Speaker 2, ... (or into `speakers` groups if the
number is known). Nothing is downloaded at runtime and the audio never leaves this machine.

Each turn is then transcribed on its own (kit/capabilities/voice.py), so the words come out per speaker without
needing word timestamps from Whisper.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from kit.config import ROOT

DIR = ROOT / "models" / "diarize"
SEGMENTATION = "pyannote-segmentation-3.0.onnx"
EMBEDDING = "3dspeaker-eres2net-en-voxceleb-16k.onnx"
RATE = 16000
THRESHOLD = 0.5  # cosine distance under which two stretches are the same voice (sherpa-onnx's default)
MIN_ON, MIN_OFF = 0.3, 0.5  # seconds: shorter speech is dropped, shorter pauses are bridged
MAX_SECONDS = 2 * 60 * 60  # a two-hour meeting; longer recordings are refused
MERGE_GAP = 1.0  # seconds: the same speaker again after a pause this short is one turn
MISSING = "the diarization models are not installed: run python scripts/fetch_vendor.py diarize (about 32 MB)"


@dataclass
class Turn:
    speaker: int  # 0-based; shown as "Speaker {speaker + 1}"
    start: float  # seconds
    end: float


def available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return (DIR / SEGMENTATION).is_file() and (DIR / EMBEDDING).is_file()


def read_wav(data: bytes) -> np.ndarray:
    """Mono float32 samples at 16 kHz from a WAV file: 16-bit PCM (the page's recordings) or 32-bit float (kokoro),
    any channel count and rate (resampled linearly; speech models don't need better)."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV file: the kit page records WAV; convert other audio to WAV first")
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        tag, size = data[pos : pos + 4], struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        body = data[pos + 8 : pos + 8 + size]
        if tag == b"fmt ":
            fmt = struct.unpack("<HHIIHH", body[:16])
        elif tag == b"data":
            raw = body
        pos += 8 + size + (size & 1)
    if fmt is None or raw is None:
        raise ValueError("broken WAV file: no fmt or data chunk")
    kind, channels, rate, _, _, bits = fmt
    if kind == 0xFFFE and len(raw):  # WAVE_FORMAT_EXTENSIBLE: the real format is in the sub-format GUID
        kind = 3 if bits == 32 and b"\x03\x00\x00\x00\x00\x00\x10\x00" in data[:200] else 1
    if kind == 1 and bits == 16:
        x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768
    elif kind == 3 and bits == 32:
        x = np.frombuffer(raw[: len(raw) // 4 * 4], dtype="<f4").astype(np.float32)
    else:
        raise ValueError(f"unsupported WAV encoding (format {kind}, {bits} bit): use 16-bit PCM")
    if channels > 1:
        x = x[: len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
    if rate != RATE and len(x):
        n = int(len(x) * RATE / rate)
        x = np.interp(np.arange(n) * (rate / RATE), np.arange(len(x)), x).astype(np.float32)
    if len(x) > MAX_SECONDS * RATE:
        raise ValueError(f"the recording is longer than {MAX_SECONDS // 3600} hours")
    return np.ascontiguousarray(x, dtype=np.float32)


def to_wav(samples: np.ndarray) -> bytes:
    """16-bit PCM mono 16 kHz WAV, for sending one turn to Whisper."""
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    head = struct.pack("<4sI4s4sIHHIIHH", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, RATE, RATE * 2, 2, 16)
    return head + struct.pack("<4sI", b"data", len(pcm)) + pcm


@lru_cache(maxsize=4)
def _diarizer(speakers: int):
    import sherpa_onnx

    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(DIR / SEGMENTATION)),
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(DIR / EMBEDDING)),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=speakers if speakers > 0 else -1, threshold=THRESHOLD),
        min_duration_on=MIN_ON,
        min_duration_off=MIN_OFF,
    )
    if not config.validate():
        raise ValueError(f"the diarization models in {DIR} are not usable: run python scripts/fetch_vendor.py diarize")
    return sherpa_onnx.OfflineSpeakerDiarization(config)


def merge(turns: list[Turn], gap: float = MERGE_GAP) -> list[Turn]:
    """Sorted turns, the same speaker's back-to-back pieces joined; speakers renumbered in order of first words."""
    out: list[Turn] = []
    for t in sorted(turns, key=lambda t: (t.start, t.end)):
        if out and out[-1].speaker == t.speaker and t.start - out[-1].end <= gap:
            out[-1].end = max(out[-1].end, t.end)
        else:
            out.append(Turn(t.speaker, t.start, t.end))
    order: dict[int, int] = {}
    for t in out:
        t.speaker = order.setdefault(t.speaker, len(order))
    return out


def diarize(samples: np.ndarray, speakers: int = 0) -> tuple[list[Turn], int]:
    """(turns, ms) for 16 kHz mono samples. `speakers`: how many people, if known (0: find out)."""
    if not available():
        raise ValueError(MISSING)
    t0 = time.perf_counter()
    if len(samples) < RATE // 2:
        return [], 0
    result = _diarizer(int(speakers)).process(samples).sort_by_start_time()
    turns = [Turn(int(s.speaker), round(float(s.start), 2), round(float(s.end), 2)) for s in result]
    return merge(turns), int((time.perf_counter() - t0) * 1000)


def cut(samples: np.ndarray, turn: Turn, pad: float = 0.15) -> np.ndarray:
    """One turn's samples, with a little audio either side so Whisper doesn't lose the first or last word."""
    a = max(int((turn.start - pad) * RATE), 0)
    b = min(int((turn.end + pad) * RATE), len(samples))
    return samples[a:b]


def stamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"
