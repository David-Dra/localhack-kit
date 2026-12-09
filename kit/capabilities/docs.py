"""docs: ask-my-documents. Upload .pdf/.md/.txt, chunk, embed via Lemonade, answer from the top matches.

shortcut: in-memory, lost on restart; persist to runs/ if the team needs it.
"""

from __future__ import annotations

import io
import re
import threading
from dataclasses import dataclass
from pathlib import PurePath

import numpy as np

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render

CHUNK_CHARS = 800
OVERLAP = 100
MAX_CHUNKS = 400  # per (app, session): keeps embedding time and memory sane on a laptop
TOP_K = 4
EMBED_BATCH = 32
TYPES = (".pdf", ".md", ".txt")
_SPACES = re.compile(r"[ \t ]+")


@dataclass
class Chunk:
    file: str
    page: int | None
    text: str
    vec: np.ndarray

    @property
    def tag(self) -> str:
        return f"[{self.file} p.{self.page}]" if self.page else f"[{self.file}]"


STORE: dict[tuple[str, str], list[Chunk]] = {}
_lock = threading.Lock()


def extract(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    """(page, text) pairs. Pages are 1-based for PDFs, None for plain text."""
    ext = PurePath(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [(i, (p.extract_text() or "").strip()) for i, p in enumerate(reader.pages, start=1)]
        except Exception as e:  # noqa: BLE001 - pypdf raises many types on broken files
            raise ValueError(f"could not read {filename}: {e}") from e
    elif ext in (".md", ".txt"):
        pages = [(None, data.decode("utf-8", errors="replace").strip())]
    else:
        raise ValueError(f"{filename}: unsupported file type {ext or '(none)'}; use {', '.join(TYPES)}")
    # PDFs often pad lines with runs of spaces; collapse them so chunks hold text, not whitespace.
    pages = [(n, _SPACES.sub(" ", t).strip()) for n, t in pages]
    pages = [(n, t) for n, t in pages if t]
    if not pages:
        raise ValueError(f"no text found in {filename} (a scanned PDF has no text layer; try a text PDF or .txt)")
    return pages


def split(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP) -> list[str]:
    out, start, step = [], 0, size - overlap
    while start < len(text):
        piece = text[start : start + size].strip()
        if piece:
            out.append(piece)
        if start + size >= len(text):
            break
        start += step
    return out


def _unit(vecs: list[list[float]]) -> list[np.ndarray]:
    arr = np.asarray(vecs, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return list(arr / norms)


def add_document(cfg: Config, app: AppSpec, session: str, filename: str, data: bytes) -> int:
    filename = PurePath(filename).name
    pieces = [(page, part) for page, text in extract(filename, data) for part in split(text)]
    key = (app.name, session)
    with _lock:
        have = len(STORE.get(key, []))
    if have + len(pieces) > MAX_CHUNKS:
        raise ValueError(
            f"{filename}: document limit reached. It needs {len(pieces)} chunks but only {MAX_CHUNKS - have} of "
            f"{MAX_CHUNKS} are left in this session. Clear the documents or upload a smaller file."
        )
    vecs: list[np.ndarray] = []
    for i in range(0, len(pieces), EMBED_BATCH):
        vecs += _unit(llm.embed(cfg, [t for _, t in pieces[i : i + EMBED_BATCH]]))
    chunks = [Chunk(filename, page, text, v) for (page, text), v in zip(pieces, vecs, strict=True)]
    with _lock:
        STORE.setdefault(key, []).extend(chunks)
    return len(chunks)


def files(app: AppSpec, session: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for c in STORE.get((app.name, session), []):
        counts[c.file] = counts.get(c.file, 0) + 1
    return counts


def clear(app: AppSpec, session: str) -> int:
    with _lock:
        return len(STORE.pop((app.name, session), []))


def top_chunks(cfg: Config, app: AppSpec, session: str, query: str, k: int = TOP_K) -> list[tuple[Chunk, float]]:
    chunks = STORE.get((app.name, session), [])
    if not chunks:
        return []
    q = _unit(llm.embed(cfg, [query]))[0]
    scores = np.stack([c.vec for c in chunks]) @ q
    order = np.argsort(-scores, kind="stable")[:k]
    return [(chunks[i], float(scores[i])) for i in order]


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    if not STORE.get((app.name, req.session)):
        raise ValueError("Add a document first: drop a .pdf, .md or .txt file into the box above.")
    query = req.input.strip() or "main topics and key facts"
    hits = top_chunks(cfg, app, req.session, query)
    context = "\n\n".join(f"{c.tag}\n{c.text}" for c, _ in hits)
    system = render(app.dir, req.prompt, context=context, input=req.input)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": req.input or "Go."}]
    result = llm.chat(cfg, messages, role="chat", model=req.model)
    result.data = {"sources": [{"file": c.file, "page": c.page, "score": round(s, 3)} for c, s in hits]}
    return result
