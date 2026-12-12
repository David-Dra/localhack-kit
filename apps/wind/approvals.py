"""Wind approvals: Homebase's contract (request, pending, get, decide) for the agent pool (kit/pool.py).

An "act" tool never runs inside the agent loop: the loop calls request() and the agent waits. David decides with
F1/F2/F3 on the exact approval shown; the pool calls decide(). A decision on anything that is not pending is refused,
so two decisions racing on one approval (F1 and the countdown, or a retry) run the action at most once: the first one
claims it ("running") before the tool runs.

Requests live in sandbox/approvals.jsonl, one JSON object per line:
    {"id": "apr-…", "tool": "draft_email", "args": {...}, "risk": "act", "request": "<the task>",
     "summary": "Open the email 'Dinner' to anna@example.com in your mail app",
     "status": "pending" | "running" | "done" | "failed" | "denied", "source": null | "key" | "voice" | "countdown",
     "created": "2026-12-12T09:30:00", "decided": null | "...", "result": null | "<tool output>",
     "handoff": {"kind": "mailto", "to", "subject", "body"}  (only after a confirmed draft_email)}
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

from kit.capabilities.agent import load_tools
from kit.pool import APPROVALS_LOCK as _lock

HERE = Path(__file__).resolve().parent
STORE = HERE / "sandbox" / "approvals.jsonl"


def _read() -> list[dict]:
    if not STORE.is_file():
        return []
    items = []
    for line in STORE.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("id"):
            items.append(item)
    return items


def _write(items: list[dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text("".join(json.dumps(i, ensure_ascii=False, default=str) + "\n" for i in items), encoding="utf-8")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _summary(tool: str, args: dict) -> str:
    if tool == "draft_email":
        return f"Open the email '{args.get('subject', '')}' to {args.get('to', '?')} in your mail app"
    return f"{tool}({json.dumps(args, ensure_ascii=False)})"


def request(tool: str, args: dict, request_text: str) -> dict:
    """File an approval request for an action and return it (status "pending")."""
    args = dict(args or {})
    item = {
        "id": f"apr-{uuid.uuid4().hex[:10]}",
        "tool": tool,
        "args": args,
        "risk": "act",
        "request": str(request_text or ""),
        "summary": _summary(tool, args),
        "status": "pending",
        "source": None,
        "created": _now(),
        "decided": None,
        "result": None,
    }
    with _lock:
        _write([*_read(), item])
    return item


def pending() -> list[dict]:
    """Requests waiting for David, newest first."""
    return [i for i in reversed(_read()) if i.get("status") == "pending"]


def get(approval_id: str) -> dict | None:
    return next((i for i in _read() if i.get("id") == approval_id), None)


def _update(approval_id: str, **changes) -> dict:
    items = _read()
    item = next(i for i in items if i.get("id") == approval_id)
    item.update(changes)
    _write(items)
    return item


def decide(approval_id: str, approve: bool, *, cfg=None, source: str = "key") -> dict:
    """David's answer. Denied: status "denied", nothing runs. Approved: the tool runs once, status "done" or "failed"
    with its result. Raises KeyError for an unknown id and ValueError when it is not pending (already decided)."""
    with _lock:
        item = get(approval_id)
        if item is None:
            raise KeyError(f"no approval request '{approval_id}'")
        if item.get("status") != "pending":
            raise ValueError(f"approval request '{approval_id}' is already {item.get('status')}")
        status = "running" if approve else "denied"
        item = _update(approval_id, status=status, source=source, decided=_now())
    if not approve:
        return item
    fn = {f.__name__: f for f in load_tools(HERE)}.get(item["tool"])
    changes: dict = {"status": "failed", "result": f"no Wind tool called '{item['tool']}'"}
    if fn is not None:
        try:
            out = fn(**(item.get("args") or {}))
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
            changes = {"status": "failed" if text.startswith("error:") else "done", "result": text}
            if isinstance(out, dict) and out.get("kind") == "mailto":
                changes["handoff"] = out
        except Exception as e:  # noqa: BLE001 - the failure is the result David sees
            changes = {"status": "failed", "result": f"{type(e).__name__}: {e}"}
    with _lock:
        return _update(approval_id, **changes)
