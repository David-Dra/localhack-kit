"""vault: an always-on archive for invoices, photos and paperwork. Nothing leaves this machine.

File a document (POST /api/apps/<app>/vault):
  1. read it: the PDF's text layer, .md/.txt as is, or a photo through the vision model (prompts/_read.md);
  2. the chat model names it, dates it and picks a folder, reusing existing folders (prompts/_classify.md);
  3. the file lands in apps/<app>/sandbox/<Folder>/<YYYY-MM-DD Title>.<ext>, folders made as needed;
  4. a card (title, date, folder, summary) and the text are chunked and embedded into sandbox/.vault/.
Ask (POST /run): the closest passages plus a catalog of every document go to prompts/system.md; the answer names
the document as [D7] and quotes the passage. The REST routes in server.py expose the same functions to other tools.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePath

import numpy as np

from kit import llm, sandbox
from kit.apps import AppSpec, RunRequest
from kit.capabilities import docs
from kit.config import Config
from kit.prompts import render

TEXT_TYPES = (".pdf", ".md", ".txt")
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
TYPES = TEXT_TYPES + tuple(IMAGE_TYPES)
MAX_BYTES = 50 * 1024 * 1024
MAX_CHUNKS_PER_DOC = 300  # a 100-page PDF still files in a minute or two; the rest of a longer one isn't searched
CLASSIFY_CHARS = 6000  # what the model reads to name and file a document
TOP_K = 6  # passages per question
PER_DOC = 2  # at most this many of them from one document, so one long file can't crowd out the rest
CATALOG_MAX = 150  # documents listed in the prompt (newest first), so "everything from 2024" questions work
DEFAULT_FOLDER = "Unsorted"
INDEX_DIR = ".vault"  # hidden: sandbox snapshots and the file links skip it

_locks: dict[Path, threading.Lock] = {}
_cache: dict[Path, tuple[int, Index]] = {}


def today() -> dt.date:
    return dt.date.today()


@dataclass
class Document:
    id: int
    title: str
    date: str  # the document's own date, YYYY-MM-DD ("" if it has none)
    folder: str  # "Invoices/Household"
    path: str  # inside the vault: "Invoices/Household/2025-03-14 Washing machine.pdf"
    original: str  # the uploaded file name
    sha256: str
    kind: str = ""
    tags: list[str] = field(default_factory=list)
    summary: str = ""
    added: str = ""
    size: int = 0

    @property
    def tag(self) -> str:
        return f"D{self.id}"


@dataclass
class Index:
    docs: list[Document] = field(default_factory=list)
    chunks: list[dict] = field(default_factory=list)  # {"doc": id, "page": int | None, "text": str}
    vectors: np.ndarray | None = None  # one unit-length row per chunk
    model: str = ""  # embedding model the vectors came from
    next_id: int = 1

    def by_id(self) -> dict[int, Document]:
        return {d.id: d for d in self.docs}


# ---------- storage ----------
def root(app: AppSpec) -> Path:
    return sandbox.folder(app)


def _lock(app: AppSpec) -> threading.Lock:
    return _locks.setdefault(root(app).resolve(), threading.Lock())


def load(app: AppSpec) -> Index:
    meta = root(app) / INDEX_DIR / "index.json"
    if not meta.is_file():
        return Index()
    stamp = meta.stat().st_mtime_ns
    key = meta.resolve()
    hit = _cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    raw = json.loads(meta.read_text(encoding="utf-8"))
    vec_file = meta.parent / "vectors.npy"
    vectors = np.load(vec_file) if vec_file.is_file() else None
    idx = Index(
        docs=[Document(**d) for d in raw.get("docs", [])],
        chunks=raw.get("chunks", []),
        vectors=vectors,
        model=raw.get("model", ""),
        next_id=int(raw.get("next_id", 1)),
    )
    _cache[key] = (stamp, idx)
    return idx


def _save(app: AppSpec, idx: Index) -> None:
    folder = root(app) / INDEX_DIR
    folder.mkdir(parents=True, exist_ok=True)
    vec_tmp = folder / "vectors.tmp.npy"
    np.save(vec_tmp, idx.vectors if idx.vectors is not None else np.zeros((0, 0), dtype=np.float32))
    os.replace(vec_tmp, folder / "vectors.npy")
    body = {
        "version": 1,
        "next_id": idx.next_id,
        "model": idx.model,
        "docs": [asdict(d) for d in idx.docs],
        "chunks": idx.chunks,
    }
    tmp = folder / "index.tmp.json"
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = folder / "index.json"
    os.replace(tmp, meta)
    _cache[meta.resolve()] = (meta.stat().st_mtime_ns, idx)  # coarse mtimes (some mounts) can't serve a stale copy


def folders(idx: Index) -> list[str]:
    return sorted({d.folder for d in idx.docs}, key=str.lower)


def public(app: AppSpec, doc: Document) -> dict:
    return {**asdict(doc), "tag": doc.tag, "url": sandbox.url(app, doc.path)}


# ---------- names ----------
_BAD_NAME = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')
_BAD_FOLDER = re.compile(r"[^\w &,.()'+-]+", re.UNICODE)
_SPACE = re.compile(r"\s+")


def clean_folder(value: str, existing: list[str] = ()) -> str:
    """At most two levels ("Invoices/Household"), no "..", no odd characters; reuses an existing folder's spelling."""
    parts = []
    for part in re.split(r"[/\\]+", str(value or "")):
        part = _SPACE.sub(" ", _BAD_FOLDER.sub("", part)).strip(" .")[:40].strip()
        if part:
            parts.append(part)
    folder = "/".join(parts[:2]) or DEFAULT_FOLDER
    same = {f.lower(): f for f in existing}
    return same.get(folder.lower(), folder)


def clean_name(value: str) -> str:
    name = _SPACE.sub(" ", _BAD_NAME.sub(" ", str(value or ""))).strip(" .")
    return name[:100].rstrip(" .") or "Document"


def _date(value) -> str:
    try:
        return dt.date.fromisoformat(str(value).strip()[:10]).isoformat()
    except ValueError:
        return ""


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem} ({n}){path.suffix}")).exists():
        n += 1
    return candidate


# ---------- reading and filing ----------
def read(cfg: Config, app: AppSpec, filename: str, data: bytes, preview: str | None = None) -> list[tuple]:
    """(page, text) pairs. A photo is read by the vision model; `preview` is an optional smaller data URL of it."""
    ext = PurePath(filename).suffix.lower()
    if ext in TEXT_TYPES:
        try:
            return docs.extract(filename, data)
        except ValueError as e:
            if ext == ".pdf" and "no text found" in str(e):
                raise ValueError(f"{filename} is a scan with no text layer: upload a photo of its pages instead") from e
            raise
    if ext not in IMAGE_TYPES:
        raise ValueError(f"{filename}: the vault files {', '.join(TYPES)}")
    if preview and preview.startswith("data:image/"):
        url = preview
    else:
        url = f"data:{IMAGE_TYPES[ext]};base64,{base64.b64encode(data).decode()}"
    prompt = render(app.dir, "_read", filename=filename)
    content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]
    text = llm.chat(cfg, [{"role": "user", "content": content}], role="vision", temperature=0).text.strip()
    if not text:
        raise ValueError(f"the vision model found nothing to read in {filename}")
    return [(None, text)]


def classify(cfg: Config, app: AppSpec, filename: str, text: str, existing: list[str]) -> dict:
    """{title, date, folder, kind, tags, summary}, cleaned: the model's reply is only a suggestion."""
    prompt = render(
        app.dir,
        "_classify",
        today=today().isoformat(),
        folders="\n".join(f"- {f}" for f in existing) or "(none yet)",
        filename=filename,
        text=text[:CLASSIFY_CHARS],
    )
    reply = llm.parse_json(llm.chat(cfg, [{"role": "user", "content": prompt}], role="chat", temperature=0).text)
    tags = reply.get("tags") if isinstance(reply.get("tags"), list) else []
    return {
        "title": clean_name(reply.get("title") or PurePath(filename).stem)[:80],
        "date": _date(reply.get("date", "")),
        "folder": clean_folder(reply.get("folder", ""), existing),
        "kind": str(reply.get("kind") or "")[:30].strip().lower(),
        "tags": [str(t)[:30].strip() for t in tags if str(t).strip()][:8],
        "summary": _SPACE.sub(" ", str(reply.get("summary") or "")).strip()[:400],
    }


def card(meta: dict, filename: str) -> str:
    """The searchable summary of a document: questions often name what it is, not words inside it."""
    return (
        f"{meta['title']}\nType: {meta['kind']}\nDate: {meta['date'] or 'unknown'}\nFolder: {meta['folder']}\n"
        f"Tags: {', '.join(meta['tags'])}\nSummary: {meta['summary']}\nOriginal file: {filename}"
    )


def _embed(cfg: Config, texts: list[str]) -> np.ndarray:
    rows: list[np.ndarray] = []
    for i in range(0, len(texts), docs.EMBED_BATCH):
        rows += docs._unit(llm.embed(cfg, texts[i : i + docs.EMBED_BATCH]))
    return np.stack(rows).astype(np.float32)


def _find(idx: Index, sha: str) -> Document | None:
    return next((d for d in idx.docs if d.sha256 == sha), None)


def ingest(cfg: Config, app: AppSpec, filename: str, data: bytes, preview: str | None = None) -> dict:
    """Read, name, file and index one document. The same bytes twice: the first copy is returned, not filed again."""
    name = PurePath(filename or "document").name
    ext = PurePath(name).suffix.lower()
    if ext not in TYPES:
        raise ValueError(f"{name}: the vault files {', '.join(TYPES)}")
    if not data:
        raise ValueError(f"{name} is empty")
    if len(data) > MAX_BYTES:
        raise ValueError(f"{name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    sha = hashlib.sha256(data).hexdigest()
    if dup := _find(load(app), sha):
        return {"duplicate": True, "new_folder": False, **public(app, dup)}

    pages = read(cfg, app, name, data, preview)
    meta = classify(cfg, app, name, "\n\n".join(t for _, t in pages), folders(load(app)))
    pieces = [(None, card(meta, name))] + [(p, part) for p, t in pages for part in docs.split(t)]
    pieces = pieces[: MAX_CHUNKS_PER_DOC + 1]
    vectors = _embed(cfg, [t for _, t in pieces])
    model = llm.model_for(cfg, "embed")

    with _lock(app):
        idx = _reembedded(cfg, app, load(app), model)  # reload: another upload may have finished meanwhile
        if dup := _find(idx, sha):
            return {"duplicate": True, "new_folder": False, **public(app, dup)}
        meta["folder"] = clean_folder(meta["folder"], folders(idx))
        new_folder = meta["folder"] not in folders(idx)
        stem = clean_name(f"{meta['date']} {meta['title']}" if meta["date"] else meta["title"])
        target = _unique(root(app) / meta["folder"] / f"{stem}{ext}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        doc = Document(
            id=idx.next_id,
            path=target.relative_to(root(app)).as_posix(),
            original=name,
            sha256=sha,
            added=dt.datetime.now().isoformat(timespec="seconds"),
            size=len(data),
            **meta,
        )
        old = idx.vectors if idx.vectors is not None and len(idx.vectors) else None
        _save(
            app,
            Index(
                docs=[*idx.docs, doc],
                chunks=[
                    *idx.chunks,
                    {"doc": doc.id, "page": None, "text": pieces[0][1], "card": True},
                    *({"doc": doc.id, "page": p, "text": t} for p, t in pieces[1:]),
                ],
                vectors=vectors if old is None else np.vstack([old, vectors]),
                model=model,
                next_id=idx.next_id + 1,
            ),
        )
    return {"duplicate": False, "new_folder": new_folder, **public(app, doc)}


def _reembedded(cfg: Config, app: AppSpec, idx: Index, model: str) -> Index:
    """The index with vectors from `model` (after a profile switches embedding models). Call with the lock held."""
    rows = 0 if idx.vectors is None else len(idx.vectors)
    if not idx.chunks or (idx.model == model and rows == len(idx.chunks)):
        return idx
    fresh = Index(idx.docs, idx.chunks, _embed(cfg, [c["text"] for c in idx.chunks]), model, idx.next_id)
    _save(app, fresh)
    return fresh


def delete(app: AppSpec, doc_id: int) -> dict:
    with _lock(app):
        idx = load(app)
        doc = idx.by_id().get(doc_id)
        if doc is None:
            raise FileNotFoundError(f"no document D{doc_id} in the vault")
        keep = [i for i, c in enumerate(idx.chunks) if c["doc"] != doc_id]
        vectors = idx.vectors[keep] if idx.vectors is not None and len(idx.vectors) else idx.vectors
        _save(
            app,
            Index(
                [d for d in idx.docs if d.id != doc_id],
                [idx.chunks[i] for i in keep],
                vectors,
                idx.model,
                idx.next_id,
            ),
        )
        file = root(app) / doc.path
        file.unlink(missing_ok=True)
        folder = file.parent
        while folder != root(app) and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()  # drop folders the deletion left empty
            folder = folder.parent
    return public(app, doc)


def text_of(app: AppSpec, doc_id: int) -> str:
    idx = load(app)
    if doc_id not in idx.by_id():
        raise FileNotFoundError(f"no document D{doc_id} in the vault")
    return "\n\n".join(c["text"] for c in idx.chunks if c["doc"] == doc_id and not c.get("card"))


# ---------- finding ----------
def search(cfg: Config, app: AppSpec, query: str, k: int = TOP_K) -> list[dict]:
    """The passages closest to `query`, at most PER_DOC from one document: [{doc, page, text, score}]."""
    with _lock(app):
        idx = _reembedded(cfg, app, load(app), llm.model_for(cfg, "embed"))
    if not idx.chunks or idx.vectors is None:
        return []
    q = docs._unit(llm.embed(cfg, [query]))[0]
    scores = idx.vectors @ q
    rows: dict[int, list[int]] = {}
    for i, c in enumerate(idx.chunks):
        rows.setdefault(c["doc"], []).append(i)
    # A document ranks by its best chunk, card included (questions often say what a document is, not what's in it),
    # but the passages shown are its own text: the card is the vault's summary, not a quote.
    best = {d: float(scores[r].max()) for d, r in rows.items()}
    by_id = idx.by_id()
    hits: list[dict] = []
    for doc_id in sorted(best, key=lambda d: -best[d]):
        text_rows = [i for i in rows[doc_id] if not idx.chunks[i].get("card")] or rows[doc_id]
        for n, i in enumerate(sorted(text_rows, key=lambda i: -scores[i])[:PER_DOC]):
            c = idx.chunks[i]
            score = best[doc_id] if n == 0 else float(scores[i])
            hits.append({"doc": by_id[doc_id], "page": c["page"], "text": c["text"], "score": score})
        if len(hits) >= k:
            break
    return hits[:k]


def age(date: str, now: dt.date | None = None) -> str:
    """ "2025-03-14 (636 days ago, 1 year 8 months)": small models get return periods and warranties wrong when
    they have to count days between two dates themselves, but compare "30 days" with "89 days ago" reliably."""
    if not date:
        return "no date"
    now = now or today()
    days = (now - dt.date.fromisoformat(date)).days
    if days <= 0:
        return f"{date} (in {-days} days)" if days else f"{date} (today)"
    years, months = divmod((now.year - int(date[:4])) * 12 + now.month - int(date[5:7]) - (now.day < int(date[8:])), 12)
    span = ", ".join(
        p
        for p in (f"{years} year{'s' * (years != 1)}" if years else "", f"{months} month{'s' * (months != 1)}")
        if p and not p.startswith("0 ")
    )
    return f"{date} ({days} day{'s' * (days != 1)} ago{', ' + span if span and days >= 31 else ''})"


def _passage(app: AppSpec, hit: dict, cited: set[int]) -> dict:
    d: Document = hit["doc"]
    return {
        "tag": d.tag,
        "title": d.title,
        "date": d.date,
        "path": d.path,
        "url": sandbox.url(app, d.path),
        "page": hit["page"],
        "text": hit["text"],
        "score": round(hit["score"], 3),
        "cited": d.id in cited,
    }


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    idx = load(app)
    if not idx.docs:
        raise ValueError("The vault is empty: drop a document into the box above first.")
    question = req.input.strip()
    if not question:
        raise ValueError("Ask for something, e.g. “Find the invoice for the washing machine I bought last year.”")
    hits = search(cfg, app, question)
    context = "\n\n".join(
        f"[{h['doc'].tag}] {h['doc'].title} | {age(h['doc'].date)} | {h['doc'].path}"
        + (f" | page {h['page']}" if h["page"] else "")
        + f"\n{h['text']}"
        for h in hits
    )
    newest = sorted(idx.docs, key=lambda d: d.date or "", reverse=True)[:CATALOG_MAX]
    catalog = "\n".join(f"[{d.tag}] {d.date or 'no date'} | {d.kind or '-'} | {d.title} | {d.path}" for d in newest)
    system = render(app.dir, req.prompt, today=today().isoformat(), catalog=catalog, context=context, input=question)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    result = llm.chat(cfg, messages, role="chat", model=req.model)
    by_id = idx.by_id()
    cited = [int(n) for n in dict.fromkeys(re.findall(r"\bD(\d+)\b", result.text)) if int(n) in by_id]
    result.data = {
        "documents": [public(app, by_id[i]) for i in cited],
        "passages": [_passage(app, h, set(cited)) for h in hits],
    }
    return result
