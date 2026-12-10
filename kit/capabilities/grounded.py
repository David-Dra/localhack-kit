"""grounded: answers only from a reference the app ships in apps/<name>/knowledge/ (.md, .txt, .pdf).

Two ways to put the reference in front of the model, picked by app.yaml `grounding:`:
- cag (cache-augmented): the WHOLE reference goes into the system prompt, in a fixed order, before the question.
  The prefix is identical on every request, so Lemonade's llama.cpp reuses its KV cache: after the first question
  only the new question is processed. No retrieval step can miss the right section. Needs the reference to fit.
- rag (retrieval-augmented): the reference is embedded once (cached per file change); each question gets the
  top_k most similar sections. For references too big for the context.
- auto (default): cag if the reference is at most cag_max_tokens (estimated), else rag.

Markdown is split at headings, so a section is a unit a person wrote; every section gets an id like [S3] that the
answer cites. data = {"grounding", "sources": cited (cag) or retrieved (rag) sections}.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.capabilities import docs
from kit.config import Config
from kit.prompts import render

DEFAULT_CAG_MAX_TOKENS = 12_000  # of a 32k context: leaves room for the question, the answer and the prompt
DEFAULT_TOP_K = 5
CHARS_PER_TOKEN = 4  # rough estimate for English; only decides cag vs rag
_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$", re.M)
_CITE = re.compile(r"\[S(\d+)\b")


@dataclass
class Section:
    id: str
    title: str
    file: str
    text: str

    @property
    def block(self) -> str:
        return f"[{self.id}] {self.title} ({self.file})\n{self.text}"


_index: dict[tuple, tuple[list[Section], np.ndarray | None]] = {}
_lock = threading.Lock()


def knowledge_dir(app: AppSpec) -> Path:
    return Path(app.dir) / str(app.options.get("knowledge", "knowledge"))


def _files(app: AppSpec) -> list[Path]:
    folder = knowledge_dir(app)
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in docs.TYPES)


def _split_markdown(file: str, text: str) -> list[tuple[str, str]]:
    """(title, text) per heading. Text before the first heading belongs to the file's own title."""
    marks = list(_HEADING.finditer(text))
    if not marks:
        return [(Path(file).stem, text.strip())]
    out = []
    if text[: marks[0].start()].strip():
        out.append((Path(file).stem, text[: marks[0].start()].strip()))
    for i, m in enumerate(marks):
        body = text[m.end() : marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
        if body:
            out.append((m.group(2).strip(), body))
    return out


def sections(app: AppSpec) -> list[Section]:
    """The reference, in a stable order (file name, then position), numbered S1..Sn."""
    parts: list[tuple[str, str, str]] = []
    for path in _files(app):
        rel = path.relative_to(knowledge_dir(app)).as_posix()
        if path.suffix.lower() == ".md":
            parts += [(title, rel, body) for title, body in _split_markdown(rel, path.read_text(encoding="utf-8"))]
        else:
            for page, text in docs.extract(rel, path.read_bytes()):
                for j, piece in enumerate(docs.split(text), start=1):
                    where = f"p.{page}" if page else f"part {j}"
                    parts.append((f"{Path(rel).stem} {where}", rel, piece))
    return [Section(f"S{i}", title, file, body) for i, (title, file, body) in enumerate(parts, start=1)]


def estimate_tokens(secs: list[Section]) -> int:
    return sum(len(s.block) for s in secs) // CHARS_PER_TOKEN


def mode(app: AppSpec, secs: list[Section]) -> str:
    wanted = str(app.options.get("grounding", "auto")).lower()
    if wanted not in ("auto", "cag", "rag"):
        raise ValueError(f"{app.name}/app.yaml: grounding must be auto, cag or rag, not '{wanted}'")
    if wanted != "auto":
        return wanted
    limit = int(app.options.get("cag_max_tokens", DEFAULT_CAG_MAX_TOKENS))
    return "cag" if estimate_tokens(secs) <= limit else "rag"


def _fingerprint(app: AppSpec, model: str) -> tuple:
    return (str(app.dir), model, tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in _files(app)))


def _embedded(cfg: Config, app: AppSpec) -> tuple[list[Section], np.ndarray]:
    """Sections and their unit vectors, embedded once per change of the knowledge files."""
    key = _fingerprint(app, llm.model_for(cfg, "embed"))
    with _lock:
        hit = _index.get(key)
    if hit and hit[1] is not None:
        return hit  # type: ignore[return-value]
    secs = sections(app)
    vecs: list[np.ndarray] = []
    for i in range(0, len(secs), docs.EMBED_BATCH):
        vecs += docs._unit(llm.embed(cfg, [f"{s.title}\n{s.text}" for s in secs[i : i + docs.EMBED_BATCH]]))
    matrix = np.stack(vecs) if vecs else np.zeros((0, 1), dtype=np.float32)
    with _lock:
        _index.clear()  # one reference version per process is enough
        _index[key] = (secs, matrix)
    return secs, matrix


def retrieve(cfg: Config, app: AppSpec, query: str, k: int) -> list[tuple[Section, float]]:
    secs, matrix = _embedded(cfg, app)
    if not secs:
        return []
    q = docs._unit(llm.embed(cfg, [query]))[0]
    scores = matrix @ q
    order = np.argsort(-scores, kind="stable")[: k * docs.CANDIDATES if docs.reranker(cfg) else k]
    ranked = docs.rerank(cfg, query, [f"{secs[i].title}\n{secs[i].text}" for i in order], k)
    if ranked is not None:  # the reranker read each candidate with the question: its order wins
        picked = {int(order[j]): s for j, s in ranked}
    else:
        picked = {int(i): float(scores[i]) for i in order[:k]}
    return [(secs[i], picked[i]) for i in sorted(picked)]  # reference order reads better than score order


def _source(s: Section, score: float | None = None) -> dict:
    out = {"id": s.id, "file": f"{s.id} · {s.title}", "page": None, "source_file": s.file}
    if score is not None:
        out["score"] = round(score, 3)
    return out


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    secs = sections(app)
    if not secs:
        raise ValueError(f"{app.name} has no reference: add .md, .txt or .pdf files to {knowledge_dir(app)}")
    question = req.input.strip()
    if not question:
        raise ValueError("Type a question first.")
    how = mode(app, secs)
    if how == "cag":
        chosen = [(s, None) for s in secs]
    else:
        chosen = retrieve(cfg, app, question, int(app.options.get("top_k", DEFAULT_TOP_K)))
    # The question goes in the user message, never into the system prompt: the system prompt must be byte-identical
    # across questions for the KV cache to be reused (and a question must not be able to rewrite the rules).
    system = render(app.dir, req.prompt, context="\n\n".join(s.block for s, _ in chosen))
    result = llm.chat(
        cfg, [{"role": "system", "content": system}, {"role": "user", "content": question}], model=req.model
    )

    by_id = {s.id: s for s in secs}
    cited = [by_id[f"S{n}"] for n in dict.fromkeys(_CITE.findall(result.text)) if f"S{n}" in by_id]
    if how == "cag":
        sources = [_source(s) for s in cited]
    else:
        scores = {s.id: score for s, score in chosen}
        sources = [_source(s, scores.get(s.id)) | {"cited": s in cited} for s, _ in chosen]
    result.data = {
        "grounding": how,
        "reference": {"sections": len(secs), "tokens_estimate": estimate_tokens(secs), "used": len(chosen)},
        "sources": sources,
        **({"ranked_by": docs.reranker(cfg) or "similarity"} if how != "cag" else {}),
    }
    return result
