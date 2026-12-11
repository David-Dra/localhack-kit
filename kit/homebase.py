"""Homebase page helpers: the tool catalogue from apps/homebase/skills/*.py, the action-card feed, and the proactive
agent's parts (briefing and notifications, approvals, activity, files it made, uploads from a phone, the background
check)."""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import json
import logging
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from types import ModuleType

import yaml

from kit.config import read_settings

log = logging.getLogger(__name__)
_request_config = ContextVar("homebase_request_config", default=None)


@contextmanager
def request_config(cfg):
    token = _request_config.set(cfg)
    try:
        yield
    finally:
        _request_config.reset(token)


def current_config():
    return _request_config.get()


def handpicked_trust_enabled() -> bool:
    return os.environ.get("HOMEBASE_HANDPICKED_TRUST") == "1"


def _app_dir(root: Path) -> Path:
    return Path(root) / "apps" / "homebase"


def _describe(tool) -> tuple[str, str] | None:
    """(name, description) from a tool: a dict (OpenAI schema or flat) or a function."""
    if isinstance(tool, dict):
        spec = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        name = spec.get("name")
        return (str(name), str(spec.get("description") or "")) if name else None
    if callable(tool):
        doc = (tool.__doc__ or "").strip().splitlines()
        return tool.__name__, doc[0] if doc else ""
    return None


def tools(root: Path) -> list[dict]:
    """Every tool the agent gets, sorted by group then name: the same loader as the agent (apps/homebase/tools.py),
    so the wall can never list a tool the agent lacks. A broken module is skipped there, not fatal."""
    from kit.capabilities.agent import load_tools

    app_dir = _app_dir(root)
    if not (app_dir / "tools.py").is_file():
        return []
    try:
        found = load_tools(app_dir)
    except Exception as e:  # noqa: BLE001 (no skill loads yet)
        log.warning("homebase tools not loaded: %s", e)
        return []
    out = []
    for fn in found:
        d = _describe(fn)
        if d:
            out.append({"name": d[0], "group": str(getattr(fn, "group", "other")), "description": d[1]})
    return sorted(out, key=lambda t: (t["group"], t["name"]))


def group_docs(root: Path) -> dict[str, str]:
    """{skill group: the description the agent reads when it picks groups (kit/capabilities/agent.route_tools)}."""
    from kit.capabilities.agent import load_tools

    app_dir = _app_dir(root)
    if not (app_dir / "tools.py").is_file():
        return {}
    try:
        found = load_tools(app_dir)
    except Exception as e:  # noqa: BLE001
        log.warning("homebase tools not loaded: %s", e)
        return {}
    docs: dict[str, str] = {}
    for fn in found:
        g = getattr(fn, "group", None)
        if g and g not in docs:
            docs[str(g)] = str(getattr(fn, "group_doc", "") or g)
    return docs


def demo(root: Path) -> list[str]:
    """The demo reel's prompts (apps/homebase/demo.yaml `prompts:`), empty if the file is missing or broken."""
    path = _app_dir(root) / "demo.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    return [str(p) for p in (data.get("prompts") or []) if p] if isinstance(data, dict) else []


def recording(root: Path) -> dict:
    """apps/homebase/demo-recording.json (scripts/homebase_record_demo.py): {recorded, runs}; no runs when missing."""
    path = _app_dir(root) / "demo-recording.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"recorded": None, "runs": []}
    if not isinstance(data, dict):
        return {"recorded": None, "runs": []}
    runs = data.get("runs")
    return {"recorded": data.get("recorded"), "runs": runs if isinstance(runs, list) else []}


def feed(root: Path, limit: int = 50) -> list[dict]:
    """The newest `limit` cards from sandbox/feed.jsonl, newest first. Bad lines are skipped."""
    path = _app_dir(root) / "sandbox" / "feed.jsonl"
    if not path.is_file():
        return []
    cards = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            card = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            continue
        if isinstance(card, dict):
            cards.append(card)
    return list(reversed(cards[-limit:]))


def trust_status(cfg) -> dict:
    policy = module(cfg.root, "handpicked_trust")
    return policy.status(cfg, sandbox(cfg.root)) if policy else {"enabled": False, "buckets": []}


def run_feed_action(cfg, card_id: str, index: int) -> dict:
    if not trust_status(cfg)["enabled"]:
        raise ValueError("Hand Picked inbox trust is disabled.")
    with request_config(cfg):
        return _require(cfg.root, "skills/intake").run_action(card_id, index)


# ---------- the proactive agent: heartbeat, approvals, activity, made files, phone uploads ----------
# apps/homebase/heartbeat.py and approvals.py are loaded by file path (like the skills), registered in sys.modules so
# their dataclasses work, and imported again when the file changes. A missing module is not an error: routes say so.

MADE_DIRS = ("outbox", "out")  # what the agent wrote for the human, inside the app's sandbox
KINDS = {".png": "png", ".ics": "ics", ".eml": "eml", ".md": "md", ".csv": "csv"}
UPLOAD_MAX_BYTES = 20 * 1024 * 1024
UPLOAD_NAME_MAX = 120
BACKGROUND = True  # tests/conftest.py turns the heartbeat thread off; a test may turn it back on
MINUTE = 60.0  # seconds; a test shortens it
DEFAULT_CHECK_MINUTES = 15
APPROVALS_LOCK = threading.Lock()
MAX_CHECK_MINUTES = 24 * 60

_load_lock = threading.Lock()
_check_lock = threading.Lock()  # one check at a time: the background heartbeat and POST /check share the files
_loaded: dict[str, tuple[int, ModuleType]] = {}


class Unavailable(Exception):
    """A part of the proactive agent isn't in apps/homebase yet (the route answers 503)."""


def sandbox(root: Path) -> Path:
    return _app_dir(root) / "sandbox"


def module(root: Path, name: str) -> ModuleType | None:
    """apps/homebase/<name>.py, imported again when the file changed; None when it doesn't exist."""
    path = _app_dir(root) / f"{name}.py"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    key = str(path.resolve())
    with _load_lock:
        cached = _loaded.get(key)
        if cached and cached[0] == stamp:
            return cached[1]
        mod_name = f"kit_homebase_{name}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(mod_name, None)
            raise
        _loaded[key] = (stamp, mod)
        return mod


def _require(root: Path, name: str) -> ModuleType:
    mod = module(root, name)
    if mod is None:
        raise Unavailable(f"apps/homebase/{name}.py is not there yet, so Homebase has no {name} part")
    return mod


def _jsonable(value):
    """Dataclasses (and lists or dicts of them) from the app modules become plain dicts."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def _with_data(root: Path) -> None:
    """Import apps/homebase/tools.py once (cached): importing it copies the demo data into an empty sandbox."""
    try:
        module(root, "tools")
    except Exception as e:  # noqa: BLE001 - a broken skill must not take the briefing down
        log.warning("homebase tools not loaded: %s", e)


def briefing(root: Path, day: str | None = None) -> dict:
    """{date, greeting, summary, sections: [{title, items: [{text, source, when, priority}]}]} for `day` (YYYY-MM-DD,
    default today)."""
    mod = _require(root, "heartbeat")
    _with_data(root)
    return _jsonable(mod.briefing(day))


def notifications(root: Path, limit: int = 50, include_acked: bool = False) -> list[dict]:
    mod = module(root, "heartbeat")
    return _jsonable(mod.notifications(limit=limit, include_acked=include_acked)) if mod else []


def ack(root: Path, notification_id: str):
    """Mark one notification as seen. Raises LookupError for an unknown id."""
    result = _require(root, "heartbeat").ack(notification_id)
    if result is False:
        raise LookupError(f"no notification '{notification_id}'")
    return _jsonable(result)


def run_check(root: Path) -> list[dict]:
    """Run the heartbeat's check now; returns the notifications it added."""
    mod = _require(root, "heartbeat")
    _with_data(root)
    with _check_lock:
        return _jsonable(mod.run_check())


def approvals(root: Path) -> list[dict]:
    mod = module(root, "approvals")
    return _jsonable(mod.pending()) if mod else []


def decide(root: Path, approval_id: str, approve: bool, *, cfg=None, override: bool = False) -> dict:
    """Approve or reject one pending action (LookupError, from the module, for an unknown id). With a cfg the
    decision goes to the activity log; override=True runs an action the check held for review."""
    return _jsonable(_require(root, "approvals").decide(approval_id, approve, cfg=cfg, override=override))


def activity(cfg, limit: int = 50) -> list[dict]:
    """What the agent did lately (kit/activity.py); empty while that module isn't there."""
    try:
        mod = importlib.import_module("kit.activity")
    except ModuleNotFoundError as e:
        if e.name != "kit.activity":
            raise
        return []
    return _jsonable(mod.recent(cfg, "homebase", limit))


def _kind(path: Path) -> str:
    kind = KINDS.get(path.suffix.lower(), "other")
    return "qr" if kind == "png" and "qr" in path.stem.lower() else kind


def made(root: Path) -> list[dict]:
    """Files the agent wrote for the human (sandbox/outbox, sandbox/out), newest first: {path (relative to the
    sandbox, the URL tail of GET /api/homebase/made/...), kind: qr|ics|eml|md|csv|png|other, size, modified}."""
    base = sandbox(root)
    found = []
    for folder in MADE_DIRS:
        top = base / folder
        if not top.is_dir() or top.is_symlink():
            continue
        for p in top.rglob("*"):
            rel = p.relative_to(base)
            if any(part.startswith(".") for part in rel.parts) or p.is_symlink() or not p.is_file():
                continue
            st = p.stat()
            found.append((st.st_mtime, rel.as_posix(), p, st.st_size))
    found.sort(key=lambda f: (-f[0], f[1]))
    return [
        {
            "path": rel,
            "kind": _kind(p),
            "size": size,
            "modified": datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
        }
        for mtime, rel, p, size in found
    ]


def made_file(root: Path, rel: str) -> Path:
    """The file at `rel` inside sandbox/outbox or sandbox/out. FileNotFoundError for anything else, including paths
    that climb out (..), hidden files and symlinks."""
    missing = FileNotFoundError(f"no file '{rel}' in the Homebase outbox")
    parts = rel.replace("\\", "/").split("/")
    if parts[0] not in MADE_DIRS or any(p in ("", "..") or p.startswith(".") for p in parts):
        raise missing
    base = sandbox(root).resolve()
    path = base.joinpath(*parts)
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(base / parts[0]):
        raise missing
    return path


MEDIA_TYPES = {  # suffix: (content type, shown in the browser?); anything else (html, svg, js) is a download
    ".png": ("image/png", True),
    ".jpg": ("image/jpeg", True),
    ".jpeg": ("image/jpeg", True),
    ".webp": ("image/webp", True),
    ".gif": ("image/gif", True),
    ".pdf": ("application/pdf", True),
    ".md": ("text/markdown; charset=utf-8", True),
    ".txt": ("text/plain; charset=utf-8", True),
    ".csv": ("text/csv; charset=utf-8", True),
    ".json": ("application/json", True),
    ".ics": ("text/calendar; charset=utf-8", False),
    ".eml": ("message/rfc822", False),
}


def media_type(path: Path) -> tuple[str, bool]:
    return MEDIA_TYPES.get(path.suffix.lower(), ("application/octet-stream", False))


_UNSAFE = re.compile(r"[^\w. -]+")


def safe_name(name: str) -> str:
    """A name that is safe to write: no folders, no leading dot, only letters, digits and ._- or space, at most 120
    long (Rechnung März.pdf stays readable)."""
    base = _UNSAFE.sub("_", re.split(r"[\\/]", name or "")[-1]).strip(" ._") or "upload"
    stem, dot, ext = base.rpartition(".")
    if not dot or not stem:
        stem, ext = base, ""
    ext = ext[:15]
    stem = stem[: UPLOAD_NAME_MAX - len(ext) - 1].strip(" ._") or "upload"
    return f"{stem}.{ext}" if ext else stem


def save_upload(root: Path, name: str, chunks) -> dict:
    """Write one uploaded file into sandbox/inbox/ under a safe, unused name. `chunks` yields bytes; past
    UPLOAD_MAX_BYTES (or empty) it raises ValueError and nothing is kept. Returns {name, path, size}."""
    inbox = sandbox(root) / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    clean = safe_name(name)
    stem, ext = Path(clean).stem, Path(clean).suffix
    for n in range(1000):
        target = inbox / (clean if n == 0 else f"{stem}-{n}{ext}")
        try:
            fh = target.open("xb")  # never overwrites, never follows a planted symlink
        except FileExistsError:
            continue
        break
    else:
        raise ValueError(f"too many files named {clean} in the inbox")
    size = 0
    try:
        with fh:
            for chunk in chunks:
                size += len(chunk)
                if size > UPLOAD_MAX_BYTES:
                    raise ValueError(f"{clean} is over the {UPLOAD_MAX_BYTES // (1024 * 1024)} MB limit")
                fh.write(chunk)
        if size == 0:
            raise ValueError(f"{clean} is empty")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"name": target.name, "path": target.relative_to(sandbox(root)).as_posix(), "size": size}


def check_minutes(root: Path) -> int:
    """runs/settings.json `homebase_check_minutes` (0 = off), default 15."""
    value = read_settings(root).get("homebase_check_minutes", DEFAULT_CHECK_MINUTES)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_CHECK_MINUTES:
        return DEFAULT_CHECK_MINUTES
    return value


class Heartbeat(threading.Thread):
    """Runs heartbeat.run_check every `homebase_check_minutes` while the server runs. The setting is read again on
    every tick, so a change on the settings page applies without a restart. A failed check is logged; the next one
    retries."""

    def __init__(self, root: Path, tick: float | None = None):
        super().__init__(name="homebase-heartbeat", daemon=True)
        self.root, self.tick = Path(root), tick
        self.stop_event = threading.Event()
        self.last: dict | None = None  # {at, new, error} of the last background check

    def run(self) -> None:
        # A fresh install has an empty sandbox until tools.py is imported (it copies the demo data in), and that
        # used to wait for the first question. Import it here so the page, the feed and this check see the data.
        _with_data(self.root)
        since: float | None = None  # the first check runs at the first tick, then every `minutes`
        while not self.stop_event.wait(self.tick if self.tick is not None else min(MINUTE, 30.0)):
            minutes = check_minutes(self.root)
            if minutes <= 0 or (since is not None and time.monotonic() - since < minutes * MINUTE):
                continue
            since = time.monotonic()
            at = datetime.now().isoformat(timespec="seconds")
            try:
                if module(self.root, "heartbeat") is None:
                    continue
                self.last = {"at": at, "new": len(run_check(self.root)), "error": None}
            except Exception as e:  # noqa: BLE001 (a bad round must not end the heartbeat)
                log.warning("homebase heartbeat check failed: %s", e)
                self.last = {"at": at, "new": 0, "error": str(e)}

    def stop(self) -> None:
        self.stop_event.set()


def start_heartbeat(root: Path) -> Heartbeat | None:
    """The background heartbeat when apps/homebase exists and BACKGROUND is on; None otherwise."""
    if not BACKGROUND or not (_app_dir(root) / "app.yaml").is_file():
        return None
    beat = Heartbeat(root)
    beat.start()
    return beat
