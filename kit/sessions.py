"""Saved sessions: every question and answer of an app, kept in runs/sessions/<app>/<id>.json (git-ignored).

A session also remembers its model: a run in that session that names no model uses it, None means the profile's.
Only sessions created through `create` are saved; a run with any other session name (like "default") is not.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path

from kit.apps import AppSpec, NotFound
from kit.config import Config

ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
TITLE_CHARS = 60
# Big values a message does not need to be shown again: the recorded voice reply and the uploaded photo.
DROP_KEYS = ("audio_b64", "image")

# The model role each capability calls, and the Lemonade label a model needs to fit it.
ROLE = {
    "chat": "chat",
    "docs": "chat",
    "voice": "chat",
    "agent": "chat",
    "vision": "vision",
    "imagegen": "image",
    "grounded": "chat",
    "vault": "chat",
}
LABEL = {
    "grounded": "chat",
    "vault": "chat",
    "chat": "chat",
    "docs": "chat",
    "voice": "chat",
    "agent": "tool-calling",
    "vision": "vision",
    "imagegen": "image",
}

_lock = threading.Lock()


def folder(cfg: Config, app: AppSpec) -> Path:
    return cfg.root / "runs" / "sessions" / app.name


def _path(cfg: Config, app: AppSpec, sid: str) -> Path:
    if not ID.match(sid):
        raise NotFound(f"no session '{sid}' in app '{app.name}'")
    return folder(cfg, app) / f"{sid}.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _write(path: Path, session: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(session, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # a crash mid-write never leaves half a session


def is_saved(cfg: Config, app: AppSpec, sid: str) -> bool:
    return bool(ID.match(sid)) and _path(cfg, app, sid).is_file()


def create(cfg: Config, app: AppSpec, model: str | None = None) -> dict:
    with _lock:
        while True:
            sid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
            path = _path(cfg, app, sid)
            if not path.exists():
                break
        now = _now()
        session = {"id": sid, "app": app.name, "title": "", "model": model or None, "created": now, "updated": now}
        _write(path, {**session, "messages": []})
    return {**session, "messages": []}


def get(cfg: Config, app: AppSpec, sid: str) -> dict:
    path = _path(cfg, app, sid)
    if not path.is_file():
        raise NotFound(f"no session '{sid}' in app '{app.name}'")
    return json.loads(path.read_text(encoding="utf-8"))


def summaries(cfg: Config, app: AppSpec) -> list[dict]:
    """Newest first, without the messages."""
    out = []
    for path in folder(cfg, app).glob("*.json"):
        try:
            s = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue  # a broken file must not hide the other sessions
        messages = s.pop("messages", [])
        out.append({**s, "count": len(messages)})
    return sorted(out, key=lambda s: (s.get("updated", ""), s.get("id", "")), reverse=True)


def update(cfg: Config, app: AppSpec, sid: str, changes: dict) -> dict:
    """Change `model` (None = the profile's) and/or `title`. Other keys are refused."""
    unknown = set(changes) - {"model", "title"}
    if unknown:
        raise ValueError(f"a session's {', '.join(sorted(unknown))} cannot be changed (only model and title)")
    with _lock:
        session = get(cfg, app, sid)
        if "model" in changes:
            session["model"] = changes["model"] or None
        if "title" in changes:
            session["title"] = str(changes["title"] or "").strip()[:TITLE_CHARS]
        session["updated"] = _now()
        _write(_path(cfg, app, sid), session)
    return session


def delete(cfg: Config, app: AppSpec, sid: str) -> bool:
    with _lock:
        path = _path(cfg, app, sid)
        if not path.is_file():
            raise NotFound(f"no session '{sid}' in app '{app.name}'")
        path.unlink()
    return True


def model_for(cfg: Config, app: AppSpec, sid: str) -> str | None:
    """The model a run in this session should use, or None (the profile's) for an unsaved session."""
    return get(cfg, app, sid).get("model") if is_saved(cfg, app, sid) else None


def append(cfg: Config, app: AppSpec, sid: str, message: dict) -> None:
    """Add one answered question. The first one names the session."""
    if not is_saved(cfg, app, sid):
        return
    message = {k: v for k, v in message.items() if k not in DROP_KEYS}
    with _lock:
        session = get(cfg, app, sid)
        session["messages"].append({"ts": _now(), **message})
        if not session["title"]:
            first = message.get("transcript") or message.get("input") or f"({message.get('prompt', 'run')})"
            session["title"] = " ".join(str(first).split())[:TITLE_CHARS]
        session["updated"] = _now()
        _write(_path(cfg, app, sid), session)
