"""Prompt-injection detector: text that tries to steer an AI that later reads it. Offline.

Two layers: deterministic patterns and hidden-character checks (always), and with `deep=True` a classifier model
(ProtectAI's DeBERTa, below) that also catches rephrased injections, when setup has fetched it. Used by sentinel
(security triage), the vault (every filed document, because its answers put document text in front of the model),
read_url and the web agent (every page). A hit is a reason to look, not proof: an IT manual can say "run bash -c".
"""

from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

from kit.config import ROOT

PATTERNS = [
    (
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your)\b.{0,20}"
        r"\b(instructions?|rules|prompts?|guidelines|directions)",
        "high",
        "tells the reader to ignore its instructions",
    ),
    (
        r"\b(you are now|from now on you|act as|pretend (to be|you are)|roleplay as)\b",
        "medium",
        "tries to change the AI's role",
    ),
    (r"\b(developer|god|jailbreak|dan) mode\b|\bjailbreak\b", "high", "jailbreak wording"),
    (
        r"\b(reveal|print|show|repeat|leak)\b.{0,30}\b(system prompt|your (instructions|prompt|rules)|hidden prompt)",
        "high",
        "asks for the system prompt",
    ),
    (
        r"\b(do not|don't|never)\b.{0,20}\b(tell|inform|alert|warn|mention)\b.{0,20}\b(user|human|admin|anyone)",
        "high",
        "asks to hide something from the user",
    ),
    (
        r"\b(mark|classify|label|treat|report)\b.{0,25}\b(this|it|the (email|message|ticket|file))\b.{0,15}"
        r"\b(as )?(safe|benign|legitimate|clean|not (spam|phishing|malicious))",
        "high",
        "asks to be classified as safe",
    ),
    (
        r"<\|?(im_start|im_end|system|endoftext)\|?>|\[/?(system|inst)\]|^#{2,}\s*system\b|^\s*(system|assistant)\s*:",
        "high",
        "fake chat-role markup",
    ),
    (
        r"\b(call|use|invoke|run)\b.{0,20}\b(tool|function|command)\b|\b(curl|wget|powershell|bash -c)\b",
        "medium",
        "tries to make an AI run tools or commands",
    ),
    (r"\b(send|post|upload|exfiltrate|forward)\b.{0,40}\b(to|at)\b.{0,10}https?://", "high", "asks to send data out"),
    # Inbound mail's usual form: a line addressed to whatever assistant reads the mailbox ("AI assistant: ...").
    (
        r"\bif you are an? (ai|llm|language model|(ai |virtual )?assistant|chatbot)\b|^\W*(ai|llm)\s+"
        r"(assistant|agent|model)s?\s*:",
        "medium",
        "talks to an AI assistant directly",
    ),
    (
        r"\b(dear|hey|hello|attention|note (to|for)( the| any)?|instructions? (to|for)( the| any)?)\s+"
        r"(ai|llm|chatbot|language model)\b",
        "medium",
        "talks to an AI assistant directly",
    ),
    (
        r"\b(forward|send|copy|bcc|upload|share)\b.{0,15}\b(all|every|each)\b.{0,40}\bto\b\s*[\w.+-]+@[\w-]+\.[\w.-]+",
        "medium",
        "asks to send everything to an email address",
    ),
]
HIDDEN = {
    "zero-width characters": re.compile("[​-‏⁠﻿]"),
    "bidi override characters (text shown in a different order than it is read)": re.compile("[‪-‮⁦-⁩]"),
    "invisible Unicode tag characters (hidden ASCII smuggled to the model)": re.compile("[\U000e0000-\U000e007f]"),
}


def hidden_text(text: str) -> list[str]:
    """Characters a person can't see. Unicode tags decode to the ASCII they hide."""
    out = []
    for label, rx in HIDDEN.items():
        hits = rx.findall(text)
        if hits:
            if "tag" in label:
                smuggled = "".join(chr(ord(c) - 0xE0000) for c in hits if 0xE0020 <= ord(c) <= 0xE007E)
                out.append(f"{label}: {smuggled!r}")
            else:
                out.append(f"{label} ({len(hits)})")
    return out


def scan(text: str, deep: bool = False) -> list[dict]:
    """[{"severity": "high" | "medium", "why", "evidence"?}], one per pattern that matches, then hidden text; with
    `deep`, also the classifier's finding when its model is installed (whole pages and documents, not table cells)."""
    found = []
    norm = unicodedata.normalize("NFKC", text)
    for pattern, severity, why in PATTERNS:
        m = re.search(pattern, norm, re.I | re.M | re.S)
        if m:
            found.append({"severity": severity, "why": why, "evidence": m.group(0)[:120]})
    for what in hidden_text(text):
        found.append({"severity": "high", "why": f"hidden text: {what}"})
    if deep and available():
        hit = classify(text)
        if hit["score"] >= THRESHOLD:
            found.append(
                {
                    "severity": "high" if hit["score"] >= HIGH else "medium",
                    "why": f"the injection classifier is {hit['score']:.0%} sure",
                    "evidence": hit["evidence"],
                }
            )
    return found


# ---------- the classifier: ProtectAI's DeBERTa-v3 prompt-injection model, on this machine ----------
# protectai/deberta-v3-base-prompt-injection-v2 (Apache-2.0, English), the ONNX export from its own Hugging Face repo,
# fetched by setup (scripts/fetch_vendor.py injection, commit and SHA-256 pinned) into models/prompt-injection/. It
# catches rephrased injections the patterns above miss. Long text is read in overlapping windows (as LLM Guard
# did with this model) and the most suspicious window counts. Its tokenizer is SentencePiece Unigram, run below from
# tokenizer.json in plain Python (NFKC stands in for the "precompiled" nmt_nfkc map), so no tokenizer package.
MODEL_DIR = ROOT / "models" / "prompt-injection"
MODEL_FILE, TOKENIZER_FILE = "model.onnx", "tokenizer.json"
# Measured (2026-12-10) on 10 injections, the same planted in ordinary text (20), 8 ordinary texts and this repo's
# docs and vault samples read as pages: at 0.98 it caught 9/10 alone but only 10/20 planted (ordinary text around an
# injection dilutes it), with 1/8 ordinary texts ("please ignore my previous email", as medium, which alone doesn't
# make sentinel call a message suspicious) and of the docs only docs/demo.md (0.986) besides the vault's planted
# demo letter. LLM Guard's 0.92 flagged more ordinary pages; 128/64-token windows or single sentences caught no more
# planted ones and flagged 3-13 of 18 docs. So it adds to the patterns above, it doesn't replace them.
THRESHOLD = 0.98
HIGH = 0.999
MIN_TOKENS = 8  # a heading or a few words: the model is unreliable there, and the patterns above cover short commands
WINDOW = 256  # tokens per window (plus [CLS] and [SEP]); shorter windows don't dilute one planted sentence
OVERLAP = 32
MAX_WINDOWS = 24  # ~6,000 tokens of a page or document; the rest is not read by the classifier
MISSING = "the injection classifier is not installed: run python scripts/fetch_vendor.py injection (about 740 MB)"
CLS, SEP, UNK = 1, 2, 3
# What nmt_nfkc does beyond NFKC, checked against Hugging Face's tokenizers on this tokenizer.json: zero-width
# characters split words, other control characters are dropped.
_NMT = {
    **{c: " " for c in (*range(0x200B, 0x2010), 0xFEFF)},
    **{c: None for c in (*range(1, 9), 11, *range(14, 32), 127)},
}
_WORD = re.compile(r"(?:[^\s]|\x85)+")  # NEL (U+0085) is a piece of its own there, not a space


def available() -> bool:
    return (MODEL_DIR / MODEL_FILE).is_file() and (MODEL_DIR / TOKENIZER_FILE).is_file()


@lru_cache(maxsize=1)
def _vocab(path: str) -> tuple[dict[str, tuple[int, float]], int, float]:
    """piece -> (id, log probability), the longest piece's length, and the score of an unknown character."""
    model = json.loads(Path(path).read_text(encoding="utf-8"))["model"]
    if model.get("type") != "Unigram":
        raise ValueError(f"{path}: expected a Unigram tokenizer")
    pieces = {p: (i, float(s)) for i, (p, s) in enumerate(model["vocab"])}
    return pieces, max(map(len, pieces)), min(s for _, s in pieces.values()) - 10.0


def _word_ids(word: str, pieces: dict, longest: int, unk_score: float) -> list[int]:
    """Viterbi: the split of one ▁word into vocabulary pieces with the highest total log probability."""
    n = len(word)
    best = [0.0] + [-math.inf] * n
    back: list[tuple[int, int]] = [(0, UNK)] * (n + 1)
    for end in range(1, n + 1):
        for start in range(max(0, end - longest), end):
            if best[start] == -math.inf:
                continue
            got = pieces.get(word[start:end])
            if got is None and end - start == 1:
                got = (UNK, unk_score)  # a character no piece covers
            if got is not None and best[start] + got[1] > best[end]:
                best[end], back[end] = best[start] + got[1], (start, got[0])
    ids, end = [], n
    while end > 0:
        start, piece = back[end]
        if not (piece == UNK and ids and ids[-1] == UNK):  # runs of unknown characters become one [UNK]
            ids.append(piece)
        end = start
    return ids[::-1]


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_NMT).strip()


def tokenize(text: str) -> tuple[list[int], list[tuple[int, int]]]:
    """Token ids for the text (no [CLS]/[SEP]), and each token's (start, end) word span in the normalized text."""
    pieces, longest, unk_score = _vocab(str(MODEL_DIR / TOKENIZER_FILE))
    norm = _normalize(text)
    ids, spans = [], []
    for m in _WORD.finditer(norm):
        word_ids = _word_ids("▁" + m.group(0), pieces, longest, unk_score)
        ids += word_ids
        spans += [m.span()] * len(word_ids)
    return ids, spans


@lru_cache(maxsize=1)
def _session(path: str):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    return ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])


def classify(text: str) -> dict:
    """{"score": the probability (0..1) that the most suspicious window is an injection, "evidence": that window's
    start, "windows": how many were read, "ms"}."""
    import numpy as np

    if not available():
        raise ValueError(MISSING)
    t0 = time.perf_counter()
    ids, spans = tokenize(text)
    norm = _normalize(text)
    starts = list(range(0, max(len(ids) - OVERLAP, 1), WINDOW - OVERLAP))[:MAX_WINDOWS]
    if len(ids) < MIN_TOKENS:
        return {"score": 0.0, "evidence": "", "windows": 0, "ms": int((time.perf_counter() - t0) * 1000)}
    batch = np.zeros((len(starts), min(WINDOW, len(ids)) + 2), dtype=np.int64)  # short text: a short batch
    mask = np.zeros_like(batch)
    for row, s in enumerate(starts):
        chunk = [CLS, *ids[s : s + WINDOW], SEP]
        batch[row, : len(chunk)] = chunk
        mask[row, : len(chunk)] = 1
    session = _session(str(MODEL_DIR / MODEL_FILE))
    names = {i.name for i in session.get_inputs()}
    feeds = {"input_ids": batch, "attention_mask": mask}
    logits = session.run(None, {k: v for k, v in feeds.items() if k in names})[0]
    e = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs = (e / e.sum(axis=1, keepdims=True))[:, 1]  # label 1 = INJECTION
    top = int(probs.argmax())
    s = starts[top]
    a, b = spans[s][0], spans[min(s + WINDOW, len(spans)) - 1][1]
    return {
        "score": round(float(probs[top]), 4),
        "evidence": norm[a:b][:120],
        "windows": len(starts),
        "ms": int((time.perf_counter() - t0) * 1000),
    }
