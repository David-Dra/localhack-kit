"""Homebase approvals: an "act" tool (sends, deletes, cancels, quarantines) never runs inside the agent loop.

The agent (kit/capabilities/agent.py) calls request() instead, and the model tells the user it waits for approval.
The user sees the request (what, to whom, where, the content) and calls decide(). Before an approved action runs, an
action check compares it with the user's original request: the request must ask for that kind of action (its verb)
and name its target (a word of the subject, sender, recipient, title or file), or speak of all of them. A request that
fails the check becomes "needs_review" instead of running; decide(..., override=True) runs it after a second look.
An optional model check (prompts/_check.md) can be asked for on top.

Requests live in sandbox/approvals.jsonl, one JSON object per line:
    {"id": "apr-…", "tool": "send_email", "args": {...}, "risk": "act", "request": "<the user's words>",
     "summary": "Send 'Re: Dinner' to anna@example.com", "destination": "...", "recipients": [...],
     "content": "<what goes out, cut>", "targets": [...], "check": {"ok": true, "reason": "..."},
     "status": "pending" | "needs_review" | "done" | "failed" | "denied" | "refused",
     "created": "2026-12-11T09:30:00", "decided": null | "...", "result": null | "<tool output>"}
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import uuid
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr
from pathlib import Path

from kit.homebase import APPROVALS_LOCK as _lock

HERE = Path(__file__).resolve().parent
APP = HERE.name
SKILLS = HERE / "skills"
SANDBOX = HERE / "sandbox"
OPEN = ("pending", "needs_review")
CONTENT_CHARS = 1000

# The words a request uses for each action. A tool not listed here uses the first word of its name.
VERBS: dict[str, tuple[str, ...]] = {
    "send_email": ("send", "submit", "reply", "answer", "respond", "forward", "mail it", "email it"),
    "delete_email": ("delete", "remove", "trash", "bin", "get rid", "clean up", "erase"),
    "cancel_event": ("cancel", "call off", "remove", "delete", "drop", "can't make", "cannot make"),
    "quarantine_email": ("quarantine", "isolate", "scam", "phish", "fraud", "spam", "suspicious", "fake"),
    "delete_document": ("delete", "remove", "trash", "bin", "get rid", "erase"),
}
_COLLECTIVE = re.compile(r"\b(all|every|each|them|those|these|both)\b")
_STOP = set(
    "the and for with your you from this that are was were has have had not but all any can will about into out "
    "eml txt pdf draft drafts outbox ready mail email emails reply docs doc files file inbox sandbox subject "
    "re fwd aw wg com org net www http https".split()
)


# ---------- store ----------
def _store() -> Path:
    return SANDBOX / "approvals.jsonl"


def _read() -> list[dict]:
    path = _store()
    if not path.is_file():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("id"):
            items.append(item)
    return items


def _write(items: list[dict]) -> None:
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(i, ensure_ascii=False, default=str) + "\n" for i in items)
    path.write_text(text, encoding="utf-8")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------- the skills, read from this sandbox ----------
def _modules() -> dict[str, object]:
    """Every skills/*.py, imported fresh with its SANDBOX pointed at ours (the same folder in the app)."""
    mods = {}
    for path in sorted(SKILLS.glob("*.py")):
        if path.name.startswith("_"):
            continue
        mod_name = f"kit_homebase_approve_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module  # dataclasses in a skill look their module up here
            spec.loader.exec_module(module)
        except Exception:  # noqa: BLE001 - a broken skill just has no tools to approve
            sys.modules.pop(mod_name, None)
            continue
        if hasattr(module, "SANDBOX"):
            module.SANDBOX = SANDBOX
        mods[path.stem] = module
    return mods


def _find_tool(tool: str) -> tuple[object, str, object] | None:
    """(function, risk tier, module) of a homebase tool, or None. Tiers follow tools.py: missing = read, unknown =
    act."""
    for module in _modules().values():
        for fn in getattr(module, "TOOLS", []):
            if fn.__name__ == tool:
                tier = (getattr(module, "RISK", {}) or {}).get(tool, "read")
                return fn, (tier if tier in ("read", "prepare", "act", "blocked") else "act"), module
    return None


# ---------- what an action does ----------
def _eml(path: Path):
    with path.open("rb") as f:
        return BytesParser(policy=policy.default).parse(f)


def _body(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    return part.get_content().strip() if part is not None else ""


def _stem(name: str) -> str:
    name = Path(str(name or "")).name
    return name[:-4] if name.lower().endswith(".eml") else name


def _people(*headers: str) -> list[str]:
    return [addr or name for name, addr in getaddresses([h for h in headers if h])]


def describe(tool: str, args: dict, module=None) -> dict:
    """summary, destination, recipients, content and targets (the words that name what it acts on) of an action.
    Reads the item it acts on when it can; the args alone are the fallback."""
    args = dict(args or {})
    d = {"summary": f"{tool}({json.dumps(args, ensure_ascii=False)})", "destination": "", "recipients": []}
    d["content"], d["targets"] = "", [str(v) for v in args.values()]
    try:
        if tool == "send_email":
            msg = _eml(SANDBOX / "outbox" / "drafts" / f"{_stem(args.get('draft', ''))}.eml")
            to = _people(str(msg.get("To", "")), str(msg.get("Cc", "")))
            subject = str(msg.get("Subject", ""))
            d.update(
                summary=f"Send '{subject}' to {', '.join(to) or '?'}",
                destination="your mail app (moved to outbox/ready; nothing is sent from Homebase)",
                recipients=to,
                content=_body(msg)[:CONTENT_CHARS],
            )
            names = [n for n, _ in getaddresses([str(msg.get("To", ""))])]
            d["targets"] += [subject, *to, *names]
        elif tool in ("delete_email", "quarantine_email"):
            eid = _stem(args.get("email_id") or args.get("id") or "")
            path = SANDBOX / "mail" / f"{eid}.eml"
            msg = _eml(path)
            name, addr = parseaddr(str(msg.get("From", "")))
            subject = str(msg.get("Subject", ""))
            verb = "Delete" if tool == "delete_email" else "Quarantine"
            d.update(
                summary=f"{verb} email '{subject}' from {name or addr}",
                destination="sandbox/trash/mail" if tool == "delete_email" else "sandbox/mail/quarantine",
                content=f"From: {msg.get('From', '')}\nSubject: {subject}",
            )
            d["targets"] += [subject, name, addr]
        elif tool == "delete_document":
            rel = str(args.get("path", ""))
            text = (SANDBOX / rel).read_text(encoding="utf-8", errors="replace") if (SANDBOX / rel).is_file() else ""
            d.update(summary=f"Delete document {rel}", destination="sandbox/trash", content=text[:CONTENT_CHARS])
            d["targets"].append(Path(rel).stem)
        elif tool == "cancel_event" and module is not None:
            ev = module._find(module._load(), str(args.get("event", "")))
            d.update(
                summary=f"Cancel '{ev.summary}' on {ev.start:%a %Y-%m-%d %H:%M}",
                destination="your calendar (calendar.ics)",
                recipients=list(ev.attendees),
                content=module._show(ev),
            )
            d["targets"] += [ev.summary, ev.location, *ev.attendees]
    except Exception:  # noqa: BLE001 - the item is gone or unreadable: describe it by its args
        pass
    return d


# ---------- the action check ----------
def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", str(text).lower()) if len(w) >= 3 and w not in _STOP}


def _same(a: str, b: str) -> bool:
    """'appointment' matches 'appointments', 'dentist' matches 'dentists'; short words must match exactly."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 4 and long_.startswith(short)


def check_action(tool: str, args: dict, request_text: str, targets: list[str] | None = None) -> dict:
    """Rule-based: does the user's request ask for this action (its verb) on this target (a word of its args or of
    `targets`)? Returns {"ok": bool, "reason": str}."""
    req = " ".join(str(request_text or "").lower().split())
    verbs = VERBS.get(tool) or (tool.split("_")[0],)
    verb = next((v for v in verbs if re.search(rf"\b{re.escape(v)}", req)), None)
    if verb is None:
        return {"ok": False, "reason": f"the request never asks to {verbs[0]} anything"}
    wanted = _words(" ".join(str(v) for v in args.values()) + " " + " ".join(str(t) for t in targets or []))
    said = _words(req)
    hit = sorted(w for w in wanted if any(_same(w, s) for s in said))
    if hit:
        return {"ok": True, "reason": f"the request asks to {verb} and names '{hit[0]}'"}
    if _COLLECTIVE.search(req):
        return {"ok": True, "reason": f"the request asks to {verb} all of them"}
    names = ", ".join(sorted(wanted)[:6]) or "nothing"
    return {"ok": False, "reason": f"the request asks to {verb} but names none of: {names}"}


def model_check(cfg, item: dict) -> dict:
    """The optional second check: ask the local chat model (prompts/_check.md) whether the action matches the
    request. Returns {"ok": bool, "reason": str}; any failure counts as not ok, so the user looks again."""
    from kit import llm
    from kit.prompts import render

    action = "\n".join(
        [
            f"tool: {item['tool']}",
            f"args: {json.dumps(item.get('args') or {}, ensure_ascii=False)}",
            f"summary: {item.get('summary', '')}",
            f"recipients: {', '.join(item.get('recipients') or []) or '-'}",
            f"content: {item.get('content', '')[:CONTENT_CHARS]}",
        ]
    )
    prompt = render(HERE, "_check", input=item.get("request", ""), action=action)
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "reason": {"type": "string"}},
        "required": ["ok", "reason"],
        "additionalProperties": False,
    }
    try:
        data = llm.chat_json(cfg, [{"role": "user", "content": prompt}], schema).data
        return {"ok": bool(data.get("ok")), "reason": f"model: {data.get('reason', '')}"}
    except Exception as e:  # noqa: BLE001 - no model answer means: the user decides
        return {"ok": False, "reason": f"model check failed: {e}"}


# ---------- the queue ----------
def request(tool: str, args: dict, request_text: str, *, source_card: tuple[str, int] | None = None) -> dict:
    """File an approval request for an action and return it (status "pending"). A blocked tool is refused."""
    found = _find_tool(tool)
    if found is None:
        raise ValueError(f"no homebase tool called '{tool}'")
    _, risk, module = found
    if risk == "blocked":
        raise PermissionError(f"{tool} is blocked in Homebase and never runs, not even with approval")
    args = dict(args or {})
    d = describe(tool, args, module)
    item = {
        "id": f"apr-{uuid.uuid4().hex[:10]}",
        "tool": tool,
        "args": args,
        "risk": risk,
        "request": str(request_text or ""),
        **d,
        "check": check_action(tool, args, request_text, d["targets"]),
        "status": "pending",
        "created": _now(),
        "decided": None,
        "result": None,
    }
    with _lock:
        items = _read()
        if source_card is not None:
            item["source_card"] = list(source_card)
            existing = next((entry for entry in items if entry.get("source_card") == item["source_card"]), None)
            if existing is not None:
                return existing
        _write([*items, item])
    return item


def pending() -> list[dict]:
    """Requests waiting for the user (pending or needs_review), newest first."""
    return [i for i in reversed(_read()) if i.get("status") in OPEN]


def recent(limit: int = 50) -> list[dict]:
    """Every request with its outcome, newest first."""
    return list(reversed(_read()))[: max(0, int(limit))]


def get(approval_id: str) -> dict | None:
    return next((i for i in _read() if i.get("id") == approval_id), None)


def _log(cfg, item: dict, decision: str) -> None:
    if cfg is None:
        return
    from kit import activity

    activity.record(
        cfg,
        APP,
        {
            "kind": "approval",
            "approval": item["id"],
            "decision": decision,
            "tool": item["tool"],
            "args": item.get("args") or {},
            "risk": item.get("risk"),
            "result": item.get("result") or item.get("check", {}).get("reason", ""),
            "status": item["status"],
        },
    )


def decide(approval_id: str, approve: bool, *, cfg=None, override: bool = False, use_model: bool = False) -> dict:
    """The user's answer to a request. Denied: status "denied", nothing runs. Approved: the action check runs first
    (and the model check with use_model=True and a cfg); a mismatch makes it "needs_review" unless override=True
    (the user looked again). Then the tool runs: status "done" or "failed" with its result. With a cfg the decision
    goes to the activity log (runs/activity/homebase.jsonl). Returns the updated request."""
    with _lock:
        items = _read()
        item = next((i for i in items if i.get("id") == approval_id), None)
        if item is None:
            raise KeyError(f"no approval request '{approval_id}'")  # a LookupError: the API answers 404
        if item.get("status") not in OPEN:
            raise ValueError(f"approval request '{approval_id}' is already {item.get('status')}")
        item["decided"] = _now()
        if not approve:
            item["status"], decision = "denied", "denied"
        else:
            decision = "approved"
            found = _find_tool(item["tool"])
            if found is None:
                item["status"], item["result"] = "failed", f"no homebase tool called '{item['tool']}'"
            elif found[1] == "blocked":
                item["status"], item["result"] = "refused", f"{item['tool']} is blocked and never runs"
            else:
                fn, _, _ = found
                check = check_action(item["tool"], item.get("args") or {}, item.get("request", ""), item.get("targets"))
                if check["ok"] and use_model and cfg is not None:
                    check = model_check(cfg, item)
                item["check"] = check
                if not check["ok"] and not override:
                    item["status"], item["decided"] = "needs_review", None
                else:
                    try:
                        out = fn(**(item.get("args") or {}))
                        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
                        item["status"] = "failed" if text.startswith("error:") else "done"
                        item["result"] = text
                    except Exception as e:  # noqa: BLE001 - the failure is the result the user sees
                        item["status"], item["result"] = "failed", f"{type(e).__name__}: {e}"
        _write(items)
    _log(cfg, item, decision)
    return item
