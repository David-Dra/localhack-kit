"""docs: ask-my-documents. Upload files, chunk, embed via Lemonade, answer from the best matches.

Files: .pdf .md .txt, plus .docx .pptx .xlsx .html read by Microsoft's markitdown. PDF pages without a text layer
(scans, photos of pages) are rendered with pypdfium2 and read by the fast OCR on this machine (kit/ocr.py); pages
it can't read confidently (handwriting, a blurry photo) go to the vision model (apps/_docs/prompts/ocr.md).

Store: runs/docs.sqlite, one row per chunk with its embedding, so documents survive a restart. sqlite-vec's
vec_distance_cosine ranks them inside SQLite; without the extension (a Python built without extension loading) the
same rows are ranked with numpy. Rows remember the embed model: vectors from another model are not comparable.

Search: the closest chunks by embedding, then (when the profile has a `rerank` model downloaded) Lemonade's
/reranking model reads the query with each candidate and puts the best first. No rerank model: embedding order.
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePath

import numpy as np

from kit import llm, ocr
from kit.apps import AppSpec, RunRequest
from kit.config import ROOT, Config
from kit.prompts import render

CHUNK_CHARS = 800
OVERLAP = 100
MAX_CHUNKS = 2000  # per (app, session): keeps embedding time sane on a laptop
TOP_K = 4
CANDIDATES = 4  # the reranker reads TOP_K * CANDIDATES embedding hits and keeps the best TOP_K
EMBED_BATCH = 32
TYPES = (".pdf", ".md", ".txt", ".docx", ".pptx", ".xlsx", ".html", ".htm")
MARKITDOWN = (".docx", ".pptx", ".xlsx", ".html", ".htm")
OCR_MAX_PAGES = 20  # scanned pages per upload read by the vision model (each takes a few seconds)
OCR_MIN_CHARS = 8  # a PDF page with less text than this (none, or only a page number) is treated as a scan
OCR_PIXELS = 1600  # longest side of the page image sent to the vision model
FAST_OCR_MIN_SCORE = 0.85  # kit/ocr.py's mean character confidence needed to keep its text without the vision model
DOCS_DIR = ROOT / "apps" / "_docs"  # the OCR prompt (a folder starting with "_" is not an app)
DB_FILE = Path("runs") / "docs.sqlite"
USE_SQLITE_VEC = True  # False: rank with numpy (what happens anyway when the extension can't load)
_SPACES = re.compile(r"[ \t ]+")
_SLIDE = re.compile(r"<!-- Slide number: (\d+) -->")
_lock = threading.Lock()


@dataclass
class Chunk:
    file: str
    page: int | None
    text: str

    @property
    def tag(self) -> str:
        return f"[{self.file} p.{self.page}]" if self.page else f"[{self.file}]"


# ---------- reading files ----------
def _ocr(cfg: Config, filename: str, data: bytes, numbers: list[int]) -> dict[int, str]:
    """Text of the given PDF pages (1-based), read from page images by the vision model."""
    import pypdfium2 as pdfium

    if len(numbers) > OCR_MAX_PAGES:
        raise ValueError(
            f"{filename}: {len(numbers)} pages have no text layer (a scan); the limit for reading scans is "
            f"{OCR_MAX_PAGES} pages per file. Split the PDF or upload the pages you need."
        )
    prompt = render(DOCS_DIR, "ocr")
    pdf = pdfium.PdfDocument(data)
    out = {}
    try:
        for n in numbers:
            page = pdf[n - 1]
            w, h = page.get_size()
            image = page.render(scale=min(3.0, OCR_PIXELS / max(w, h, 1))).to_pil()
            buf = io.BytesIO()
            image.convert("RGB").save(buf, format="PNG")
            url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
            content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]
            r = llm.chat(cfg, [{"role": "user", "content": content}], role="vision")
            text = r.text.strip()
            out[n] = "" if text.lower() in ("[no text]", "no text") else text
    finally:
        pdf.close()
    return out


def _pdf(cfg: Config | None, filename: str, data: bytes) -> list[tuple[int | None, str]]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(i, (p.extract_text() or "").strip()) for i, p in enumerate(reader.pages, start=1)]
    except Exception as e:  # noqa: BLE001 - pypdf raises many types on broken files
        raise ValueError(f"could not read {filename}: {e}") from e
    scans = [n for n, t in pages if len(t) < OCR_MIN_CHARS]
    if scans and ocr.available():  # fast OCR on this machine first (~1 s a page)
        read = _fast_ocr(filename, data, scans)
        pages = [(n, read.get(n, t)) for n, t in pages]
        scans = [n for n in scans if n not in read]
    if scans and cfg is not None and cfg.models.get("vision"):  # what OCR couldn't read well: the vision model
        read = _ocr(cfg, filename, data, scans)
        pages = [(n, read.get(n, t)) for n, t in pages]
    return pages


def _fast_ocr(filename: str, data: bytes, numbers: list[int]) -> dict[int, str]:
    """Text of the given PDF pages read by kit/ocr.py, for the pages it reads confidently (enough characters, mean
    confidence >= FAST_OCR_MIN_SCORE). Handwriting or a blurry photo of a page is left to the vision model."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    out = {}
    try:
        for n in numbers[:OCR_MAX_PAGES]:
            page = pdf[n - 1]
            w, h = page.get_size()
            lines, _ = ocr.read(page.render(scale=min(3.0, OCR_PIXELS / max(w, h, 1))).to_pil())
            text = ocr.as_text(lines)
            chars = sum(len(b.text) for b in lines) or 1
            score = sum(b.score * len(b.text) for b in lines) / chars
            if len(text) >= OCR_MIN_CHARS and score >= FAST_OCR_MIN_SCORE:
                out[n] = text
    except Exception:  # noqa: BLE001 - a page OCR can't handle goes to the vision model instead
        pass
    finally:
        pdf.close()
    return out


def _markitdown(filename: str, data: bytes, ext: str) -> list[tuple[int | None, str]]:
    from markitdown import MarkItDown, StreamInfo

    try:
        result = MarkItDown(enable_plugins=False).convert_stream(
            io.BytesIO(data), stream_info=StreamInfo(extension=ext, filename=filename)
        )
    except Exception as e:  # noqa: BLE001 - each converter raises its own types on broken files
        raise ValueError(f"could not read {filename}: {e}") from e
    text = result.markdown or ""
    if ext == ".pptx":  # one "page" per slide, so answers can cite [deck.pptx p.3]
        parts = _SLIDE.split(text)
        return [(int(parts[i]), parts[i + 1].strip()) for i in range(1, len(parts) - 1, 2)] or [(None, text)]
    return [(None, text.strip())]


def extract(filename: str, data: bytes, cfg: Config | None = None) -> list[tuple[int | None, str]]:
    """(page, text) pairs. Pages are 1-based for PDFs and slides, None otherwise. With `cfg`, scanned PDF pages are
    read by the vision model; without it they count as empty."""
    ext = PurePath(filename).suffix.lower()
    if ext == ".pdf":
        pages = _pdf(cfg, filename, data)
    elif ext in (".md", ".txt"):
        pages = [(None, data.decode("utf-8", errors="replace").strip())]
    elif ext in MARKITDOWN:
        pages = _markitdown(filename, data, ext)
    else:
        raise ValueError(f"{filename}: unsupported file type {ext or '(none)'}; use {', '.join(TYPES)}")
    # PDFs often pad lines with runs of spaces; collapse them so chunks hold text, not whitespace.
    pages = [(n, _SPACES.sub(" ", t).strip()) for n, t in pages]
    pages = [(n, t) for n, t in pages if t]
    if not pages:
        hint = " (a scanned PDF has no text layer and no vision model is set to read it)" if ext == ".pdf" else ""
        raise ValueError(f"no text found in {filename}{hint}")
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


# ---------- the store ----------
_COLUMNS = (
    "id integer primary key",
    "app text not null",
    "session text not null",
    "file text not null",
    "page integer",
    "text text not null",
    "model text not null",  # the embed model: vectors from different models are not comparable
    "vec blob not null",  # float32 unit vector
    "added text not null",
)
_SCHEMA = (
    f"create table if not exists chunks({', '.join(_COLUMNS)})",
    "create index if not exists chunks_by_session on chunks(app, session)",
)


def _connect(cfg: Config) -> tuple[sqlite3.Connection, bool]:
    """A connection to runs/docs.sqlite and whether sqlite-vec loaded into it."""
    path = Path(cfg.root) / DB_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    vec = False
    if USE_SQLITE_VEC:
        try:
            import sqlite_vec

            con.enable_load_extension(True)
            sqlite_vec.load(con)
            con.enable_load_extension(False)
            vec = True
        except (ImportError, AttributeError, sqlite3.Error):
            pass  # this Python can't load extensions: rank with numpy instead
    for statement in _SCHEMA:
        con.execute(statement)
    con.execute("pragma journal_mode=wal")
    return con, vec


def files(cfg: Config, app: AppSpec, session: str) -> dict[str, int]:
    con, _ = _connect(cfg)
    with con:
        rows = con.execute(
            "select file, count(*) from chunks where app=? and session=? group by file order by min(id)",
            (app.name, session),
        ).fetchall()
    con.close()
    return dict(rows)


def has_documents(cfg: Config, app: AppSpec, session: str) -> bool:
    return bool(files(cfg, app, session))


def clear(cfg: Config, app: AppSpec, session: str) -> int:
    with _lock:
        con, _ = _connect(cfg)
        with con:
            n = con.execute("delete from chunks where app=? and session=?", (app.name, session)).rowcount
        con.close()
    return n


def add_document(cfg: Config, app: AppSpec, session: str, filename: str, data: bytes) -> int:
    """Read, chunk and embed one file into the session. A file with the same name replaces the earlier one."""
    filename = PurePath(filename).name
    pieces = [(page, part) for page, text in extract(filename, data, cfg) for part in split(text)]
    have = files(cfg, app, session)
    room = MAX_CHUNKS - (sum(have.values()) - have.get(filename, 0))
    if len(pieces) > room:
        raise ValueError(
            f"{filename}: document limit reached. It needs {len(pieces)} chunks but only {room} of "
            f"{MAX_CHUNKS} are left in this session. Clear the documents or upload a smaller file."
        )
    model = llm.model_for(cfg, "embed")
    vecs: list[np.ndarray] = []
    for i in range(0, len(pieces), EMBED_BATCH):
        vecs += _unit(llm.embed(cfg, [t for _, t in pieces[i : i + EMBED_BATCH]]))
    now = dt.datetime.now().isoformat(timespec="seconds")
    with _lock:
        con, _ = _connect(cfg)
        with con:
            con.execute("delete from chunks where app=? and session=? and file=?", (app.name, session, filename))
            con.executemany(
                "insert into chunks(app, session, file, page, text, model, vec, added) values (?,?,?,?,?,?,?,?)",
                [
                    (app.name, session, filename, page, text, model, v.astype(np.float32).tobytes(), now)
                    for (page, text), v in zip(pieces, vecs, strict=True)
                ],
            )
        con.close()
    return len(pieces)


def _nearest(cfg: Config, app: AppSpec, session: str, q: np.ndarray, n: int) -> list[tuple[Chunk, float]]:
    """The n chunks closest to the unit vector q (cosine similarity), embedded with the current embed model."""
    model = llm.model_for(cfg, "embed")
    con, vec = _connect(cfg)
    where = "app=? and session=? and model=?"
    args = (app.name, session, model)
    try:
        if vec:
            rows = con.execute(
                f"select file, page, text, 1 - vec_distance_cosine(vec, ?) as s from chunks where {where} "
                "order by s desc, id limit ?",
                (q.astype(np.float32).tobytes(), *args, n),
            ).fetchall()
        else:
            got = con.execute(f"select file, page, text, vec from chunks where {where} order by id", args).fetchall()
            if got:
                matrix = np.stack([np.frombuffer(r[3], dtype=np.float32) for r in got])
                scores = matrix @ q
                order = np.argsort(-scores, kind="stable")[:n]
                rows = [(*got[i][:3], float(scores[i])) for i in order]
            else:
                rows = []
        if not rows:
            other = con.execute(
                "select distinct model from chunks where app=? and session=? and model!=?", args
            ).fetchall()
            if other:
                raise ValueError(
                    f"these documents were embedded with {other[0][0]}, but the embed model is now {model}. "
                    "Clear the documents and upload them again."
                )
    finally:
        con.close()
    return [(Chunk(f, p, t), float(s)) for f, p, t, s in rows]


# ---------- reranking ----------
_reranker_cache: dict[str, tuple[float, bool]] = {}


def reranker(cfg: Config) -> str | None:
    """The profile's rerank model if Lemonade has it downloaded (checked once a minute), else None. Never asks
    Lemonade for a model it would have to download."""
    name = cfg.models.get("rerank") or ""
    if not name:
        return None
    key = f"{cfg.lemonade_url}|{name}"
    hit = _reranker_cache.get(key)
    # Not asked yet means ask now. (A default "checked at 0.0" read as fresh while time.monotonic(), the time since
    # boot, was under 60 s, so a machine in its first minute never used its reranker.)
    ok = hit[1] if hit else False
    if hit is None or time.monotonic() - hit[0] > 60:
        try:
            ok = name in llm.downloaded_models(cfg)
        except llm.LemonadeError:
            ok = False
        _reranker_cache[key] = (time.monotonic(), ok)
    return name if ok else None


def rerank(cfg: Config, query: str, texts: list[str], k: int) -> list[tuple[int, float]] | None:
    """The k best of `texts` for `query` as (index, relevance), best first; None when no rerank model is usable."""
    if not texts or not reranker(cfg):
        return None
    try:
        scores = llm.rerank(cfg, query, texts)
    except llm.LemonadeError:
        return None  # a broken reranker must not break search: embedding order is still a good answer
    order = sorted(range(len(texts)), key=lambda i: -scores[i])[:k]
    return [(i, scores[i]) for i in order]


def top_chunks(cfg: Config, app: AppSpec, session: str, query: str, k: int = TOP_K) -> list[tuple[Chunk, float]]:
    """The k best chunks for `query`: (chunk, score). score is the reranker's relevance when `reranker(cfg)` is
    set, else cosine similarity."""
    q = _unit(llm.embed(cfg, [query]))[0]
    hits = _nearest(cfg, app, session, q, k * CANDIDATES if reranker(cfg) else k)
    ranked = rerank(cfg, query, [c.text for c, _ in hits], k)
    if ranked is None:
        return hits[:k]
    return [(hits[i][0], s) for i, s in ranked]


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    if not has_documents(cfg, app, req.session):
        raise ValueError("Add a document first: drop a file (.pdf, .docx, .pptx, .xlsx, .md, .txt) into the box above.")
    query = req.input.strip() or "main topics and key facts"
    hits = top_chunks(cfg, app, req.session, query)
    context = "\n\n".join(f"{c.tag}\n{c.text}" for c, _ in hits)
    system = render(app.dir, req.prompt, context=context, input=req.input)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": req.input or "Go."}]
    result = llm.chat(cfg, messages, role="chat", model=req.model)
    result.data = {
        "sources": [{"file": c.file, "page": c.page, "score": round(s, 3)} for c, s in hits],
        "ranked_by": reranker(cfg) or "similarity",
    }
    return result
