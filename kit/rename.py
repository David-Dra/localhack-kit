"""Rename: file names that carry the data, `{date}_{area}_{type}_{party}_{extra}.ext`, proposed in the background and
changed on disk only after the person approves them on web/rename.html.

- Rules: apps/_rename/naming.yaml and prompts/name.md (+ name.schema.json). The folders that may be renamed are listed
  per machine in runs/rename/roots.yaml (`name: path`, git-ignored), so the page can never add a folder.
- scan() reads each file once (kit.capabilities.docs.extract), asks the chat model for the parts, builds the name in
  Python (normalised, generic for health and finance, at most 120 characters) and stores a proposal. No file changes.
- apply() renames approved proposals: it never overwrites (adds -2, -3 …), skips a file that changed since its
  proposal (size, mtime and the SHA-256 of its first MiB) and logs each rename to runs/rename/log.jsonl before doing
  it, so undo() can put a whole batch back.
- Every route answers this computer only (localhost and the same origin): names and reasons reveal document content.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated

import yaml
from fastapi import APIRouter, Body, Request
from starlette.exceptions import HTTPException

from kit import llm, prompts
from kit.access import LOOPBACK
from kit.capabilities import docs
from kit.config import Config

RULES = Path("apps") / "_rename"
STATE = Path("runs") / "rename"
NAMED = re.compile(r"^\d{4}-\d{2}-\d{2}_[a-z]+_")
UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})
HASH_BYTES = 1 << 20
_LOCK = threading.Lock()


class RenameError(ValueError):
    pass


def rules(root: Path) -> dict:
    return yaml.safe_load((root / RULES / "naming.yaml").read_text(encoding="utf-8")) or {}


def roots(root: Path) -> dict[str, Path]:
    f = root / STATE / "roots.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8")) if f.is_file() else None
    return {str(k): Path(v) for k, v in (data or {}).items()}


def _base(root: Path, name: str) -> Path:
    base = roots(root).get(name)
    if base is None or not base.is_dir():
        raise RenameError(f"unknown folder '{name}': add it to runs/rename/roots.yaml on this computer")
    return base.resolve()


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").translate(UMLAUTS)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _doc_date(value: str, file_date: date) -> tuple[date, str]:
    try:
        d = date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return file_date, "file"
    if date(1950, 1, 1) <= d <= date.today() + timedelta(days=1):
        return d, "content"
    return file_date, "file"


def build_name(fields: dict, ext: str, file_date: date, rules: dict) -> tuple[str, str]:
    """(file name, date source "content" | "file") from the model's parts. Generic areas keep only a listed type
    (the longest one found in the model's type, else "dokument"), drop extra, drop party unless allowed, no digits."""
    d, source = _doc_date(fields.get("date", ""), file_date)
    area = slug(fields.get("area")) or "other"
    kind = slug(fields.get("type"))[:40].strip("-") or "dokument"
    party, extra = slug(fields.get("party")), slug(fields.get("extra"))
    if party and (extra == party or extra.startswith(party + "-")):  # "delonghi" + "delonghi-magnifica-s"
        extra = extra[len(party) :].strip("-")
    generic = (rules.get("generic_areas") or {}).get(area)
    if generic is not None:
        kind = max((t for t in generic.get("types", []) if t in kind), key=len, default="dokument")
        party = re.sub(r"-?\d+", "", party).strip("-") if generic.get("party", False) else ""
        extra = ""
    head = f"{d.isoformat()}_{area}_{kind}"
    room = int(rules.get("max_length", 120)) - len(ext) - len(head)
    kept = []
    for part in (party, extra):
        part = part[: max(0, room - 1)].strip("-")
        if part:
            kept.append(part)
            room -= len(part) + 1
    return "_".join([head, *kept]) + ext, source


def normalise(name: str, ext: str, max_length: int = 120) -> str:
    """An edited name: each `_` part slugged, the original extension kept."""
    stem = name[: -len(ext)] if ext and name.lower().endswith(ext) else name
    out = "_".join(p for p in (slug(p) for p in stem.split("_")) if p)
    if not out:
        raise RenameError("the edited name is empty")
    return out[: max_length - len(ext)].rstrip("-_") + ext


def fingerprint(path: Path) -> dict:
    st = path.stat()
    with path.open("rb") as f:
        digest = hashlib.sha256(f.read(HASH_BYTES)).hexdigest()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": digest}


def _store(root: Path) -> Path:
    return root / STATE / "proposals.jsonl"


def _load(root: Path) -> list[dict]:
    f = _store(root)
    if not f.is_file():
        return []
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]


def _save(root: Path, items: list[dict]) -> None:
    f = _store(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")
    os.replace(tmp, f)


def _log(root: Path, entry: dict) -> None:
    f = root / STATE / "log.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False) + "\n")


def proposals(root: Path, root_name: str | None = None, status: str | None = None) -> list[dict]:
    with _LOCK:
        items = _load(root)
    return [p for p in items if (not root_name or p["root"] == root_name) and (not status or p["status"] == status)]


def _files(base: Path, skip: list[str]):
    for folder, dirs, names in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(folder) / d).is_symlink())
        for n in sorted(names):
            path = Path(folder) / n
            if n.startswith(".") or any(fnmatch.fnmatch(n, g) for g in skip) or path.is_symlink():
                continue
            if path.resolve().is_relative_to(base):
                yield path


def propose(cfg: Config, root_name: str, base: Path, path: Path, r: dict) -> dict:
    pages = docs.extract(path.name, path.read_bytes(), cfg)
    text = "\n".join(t for _, t in pages)[: int(r.get("max_text_chars", 4000))]
    file_date = datetime.fromtimestamp(path.stat().st_mtime).date()
    app_dir = cfg.root / RULES
    message = prompts.render(
        app_dir,
        "name",
        areas=", ".join(r.get("areas", [])),
        filename=path.name,
        file_date=file_date.isoformat(),
        text=text,
    )
    result = llm.chat_json(cfg, [{"role": "user", "content": message}], prompts.schema(app_dir, "name"))
    fields = result.data or {}
    new, source = build_name(fields, path.suffix.lower(), file_date, r)
    return {
        "id": uuid.uuid4().hex[:12],
        "root": root_name,
        "old": path.relative_to(base).as_posix(),
        "new": new,
        "date_source": source,
        "area": slug(fields.get("area")) or "other",
        "confidence": max(0.0, min(1.0, float(fields.get("confidence") or 0))),
        "reason": str(fields.get("reason") or "")[:200],
        "model": result.model,
        "fingerprint": fingerprint(path),
        "status": "pending",
        "created": time.time(),
    }


def scan(cfg: Config, root_name: str) -> dict:
    """Proposals for every file in one configured folder that is not named yet. Changes no file."""
    base, r = _base(cfg.root, root_name), rules(cfg.root)
    limit = int(r.get("max_files_per_run", 500))
    pending = {(p["root"], p["old"]) for p in proposals(cfg.root, status="pending")}
    found, skipped = [], []
    for path in _files(base, r.get("skip") or []):
        rel = path.relative_to(base).as_posix()
        if NAMED.match(path.name) or (root_name, rel) in pending:
            continue
        if path.suffix.lower() not in docs.TYPES:
            skipped.append({"path": rel, "why": f"type {path.suffix or '(none)'} is not read yet"})
            continue
        if len(found) >= limit:
            skipped.append({"path": rel, "why": f"over the limit of {limit} per run"})
            continue
        try:
            found.append(propose(cfg, root_name, base, path, r))
        except (ValueError, OSError, llm.LemonadeError) as e:
            skipped.append({"path": rel, "why": str(e)[:160]})
    with _LOCK:
        _save(cfg.root, _load(cfg.root) + found)
    return {"root": root_name, "proposed": len(found), "skipped": skipped}


def _free(target: Path) -> Path:
    """target, or target-2, -3 … : never a name that exists."""
    n, candidate = 2, target
    while candidate.exists():
        candidate = target.with_name(f"{target.stem}-{n}{target.suffix}")
        n += 1
    return candidate


def apply(cfg: Config, items: list[dict]) -> dict:
    """Carry out decisions: [{id, choice: approve | edit | reject, name?}]. Only pending proposals change."""
    batch = "b-" + uuid.uuid4().hex[:10]
    renamed, skipped = 0, []
    r = rules(cfg.root)
    with _LOCK:
        store = _load(cfg.root)
        by_id = {p["id"]: p for p in store}
        for item in items:
            p = by_id.get(str(item.get("id")))
            if p is None:
                skipped.append({"id": item.get("id"), "why": "unknown proposal"})
                continue
            if p["status"] != "pending":
                skipped.append({"id": p["id"], "why": "already decided"})
                continue
            choice = item.get("choice")
            if choice == "reject":
                p["status"] = "rejected"
                continue
            if choice not in ("approve", "edit"):
                skipped.append({"id": p["id"], "why": f"unknown choice {choice!r}"})
                continue
            why = _rename_one(cfg, p, item, r, batch)
            if why:
                skipped.append({"id": p["id"], "why": why})
            else:
                renamed += 1
        _save(cfg.root, store)
    return {"batch_id": batch, "renamed": renamed, "skipped": skipped}


def _rename_one(cfg: Config, p: dict, item: dict, r: dict, batch: str) -> str | None:
    try:
        base = _base(cfg.root, p["root"])
    except RenameError as e:
        return str(e)
    src = base / p["old"]
    if not src.is_file():
        return "the file is gone"
    if fingerprint(src) != p["fingerprint"]:
        p["status"] = "stale"
        return "the file changed since the proposal; scan again"
    ext = src.suffix.lower()
    try:
        name = normalise(item["name"], ext, int(r.get("max_length", 120))) if item.get("choice") == "edit" else p["new"]
    except (KeyError, RenameError):
        return "edit needs a name"
    if name == src.name:
        p.update(status="renamed", batch=batch, renamed_to=p["old"])
        return None
    target = _free(src.with_name(name))
    if target.parent != src.parent:
        return "the new name must stay in the same folder"
    new_rel = target.relative_to(base).as_posix()
    _log(
        cfg.root, {"batch": batch, "id": p["id"], "root": p["root"], "old": p["old"], "new": new_rel, "ts": time.time()}
    )
    os.rename(src, target)
    p.update(status="renamed", batch=batch, renamed_to=new_rel)
    return None


def undo(cfg: Config, batch_id: str) -> dict:
    """Put every file of one batch back under its old name (newest first). A file that moved on is left alone."""
    log = cfg.root / STATE / "log.jsonl"
    entries = (
        [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.strip()] if log.is_file() else []
    )
    entries = [e for e in entries if e.get("batch") == batch_id and "new" in e]
    restored, left = 0, []
    with _LOCK:
        store = _load(cfg.root)
        by_id = {p["id"]: p for p in store}
        for e in reversed(entries):
            try:
                base = _base(cfg.root, e["root"])
            except RenameError:
                left.append(e["new"])
                continue
            src, dst = base / e["new"], base / e["old"]
            if src.is_file() and not dst.exists():
                os.rename(src, dst)
                restored += 1
                if e["id"] in by_id:
                    by_id[e["id"]].update(status="pending", batch=None, renamed_to=None)
            else:
                left.append(e["new"])
        _save(cfg.root, store)
    if restored:
        _log(cfg.root, {"undo": batch_id, "restored": restored, "ts": time.time()})
    return {"batch_id": batch_id, "restored": restored, "left": left}


def _local(request: Request) -> None:
    if not request.client or request.client.host not in LOOPBACK or request.url.hostname not in LOOPBACK:
        raise HTTPException(403, "Renaming works on this computer only (localhost).")
    if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
        raise HTTPException(403, "Open the rename page on this computer.")


def router(cfg: Config) -> APIRouter:
    api = APIRouter(prefix="/api/rename", tags=["rename"])
    job: dict = {"state": "idle"}
    job_lock = threading.Lock()

    def run(name: str) -> None:
        try:
            job.update(state="done", result=scan(cfg, name), finished=time.time())
        except Exception as e:  # noqa: BLE001  shown on the page, the thread must not die silently
            job.update(state="failed", error=str(e)[:300], finished=time.time())

    @api.get("/roots")
    def list_roots(request: Request):
        _local(request)
        return {"roots": [{"name": n, "exists": p.is_dir()} for n, p in roots(cfg.root).items()]}

    @api.get("/scan")
    def scan_state(request: Request):
        _local(request)
        return job

    @api.post("/scan")
    def start_scan(request: Request, root: Annotated[str, Body(embed=True)]):
        _local(request)
        with job_lock:
            if job.get("state") == "running":
                raise HTTPException(409, "a scan is already running")
            try:
                _base(cfg.root, root)
            except RenameError as e:
                raise HTTPException(400, str(e)) from e
            job.clear()
            job.update(state="running", root=root, started=time.time())
            threading.Thread(target=run, args=(root,), daemon=True, name="rename-scan").start()
        return job

    @api.get("/proposals")
    def list_proposals(request: Request, root: str | None = None, status: str | None = "pending"):
        _local(request)
        return {"proposals": proposals(cfg.root, root, status or None)}

    @api.post("/decisions")
    def decide(request: Request, items: Annotated[list[dict], Body(embed=True)]):
        _local(request)
        return apply(cfg, items)

    @api.post("/undo")
    def undo_batch(request: Request, batch_id: Annotated[str, Body(embed=True)]):
        _local(request)
        return undo(cfg, batch_id)

    return api
