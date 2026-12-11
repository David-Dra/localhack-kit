"""Activity log: what an agent app did, one JSON line per tool call or approval decision.

Kept in runs/activity/<app>.jsonl (git-ignored). The agent writes it when app.yaml has `activity: true`
(kit/capabilities/agent.py), and an app's approvals record each decision here. Each line:
    {"time": "2026-12-11T09:30:00", "tool": "send_email", "args": {...}, "risk": "act",
     "result": "<first 300 characters>", "status": "ok" | "error" | "pending" | "blocked" | ..., ...extra keys}
Writing the log never breaks a run: a disk problem is logged as a warning and the event is dropped.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime
from pathlib import Path

from kit.config import Config

log = logging.getLogger(__name__)

RESULT_HEAD = 300  # characters of a tool's result kept in the log
ARG_HEAD = 300  # characters of each string argument kept in the log
_lock = threading.Lock()


def _file(cfg: Config, app_name: str) -> Path:
    if not re.fullmatch(r"[\w.\-]+", app_name or "") or app_name.startswith("."):
        raise ValueError(f"'{app_name}' is not a valid app name")
    return Path(cfg.root) / "runs" / "activity" / f"{app_name}.jsonl"


def _head(value, limit: int):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…"
    if isinstance(value, dict):
        return {str(k): _head(v, limit) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_head(v, limit) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return _head(str(value), limit)


def record(cfg: Config, app_name: str, event: dict) -> dict:
    """Append one event to the app's log and return it as stored (with `time`, the result cut to its head)."""
    stored = {"time": datetime.now().isoformat(timespec="seconds"), **_head(dict(event), ARG_HEAD)}
    if "result" in event:
        result = event["result"]
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        stored["result"] = _head(text, RESULT_HEAD)
    path = _file(cfg, app_name)
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(stored, ensure_ascii=False, default=str) + "\n")
    except OSError as e:
        log.warning("activity log for %s not written: %s", app_name, e)
    return stored


def recent(cfg: Config, app_name: str, limit: int = 50) -> list[dict]:
    """The newest `limit` events of the app, newest first. Broken lines are skipped."""
    path = _file(cfg, app_name)
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events[::-1][: max(0, int(limit))]
