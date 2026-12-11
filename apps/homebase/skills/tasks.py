"""tasks: a to-do list in sandbox/todo.md, plus tasks pulled from the inbox, a daily briefing and a weekly review.

Line format: `- [ ] Pay rent (due: 2026-12-15) (from: mail:rent.eml)`. Stdlib only.
"""

from __future__ import annotations

import email
import email.policy
import json
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

GROUP = "tasks"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

_LINE = re.compile(r"^- \[( |x)\] (.*?)(?: \(due: (\d{4}-\d{2}-\d{2})\))?(?: \(from: (.*?)\))?\s*$")
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_REQUEST = re.compile(
    r"\b(please|by (?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d)|"
    r"due|deadline|until)\b",
    re.I,
)
_BILL = re.compile(r"\b(bill|invoice|payment|pay|rent|subscription)\b", re.I)


# ---------- storage ----------
def _todo() -> Path:
    return SANDBOX / "todo.md"


def _load() -> list[dict]:
    path = _todo()
    if not path.is_file():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _LINE.match(line.strip())
        if m:
            items.append(
                {
                    "done": m.group(1) == "x",
                    "text": m.group(2).strip(),
                    "due": m.group(3) or "",
                    "source": m.group(4) or "",
                }
            )
    return items


def _save(items: list[dict]) -> None:
    lines = ["# To-do", ""]
    for t in items:
        line = f"- [{'x' if t['done'] else ' '}] {t['text']}"
        if t["due"]:
            line += f" (due: {t['due']})"
        if t["source"]:
            line += f" (from: {t['source']})"
        lines.append(line)
    _todo().parent.mkdir(parents=True, exist_ok=True)
    _todo().write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fmt(t: dict) -> str:
    s = f"[{'x' if t['done'] else ' '}] {t['text']}"
    if t["due"]:
        s += f" (due {t['due']})"
    return s


# ---------- dates ----------
def _parse_day(text: str, ref: date) -> str:
    """A due date found in free text, as YYYY-MM-DD, relative to ref; '' if none."""
    low = (text or "").lower().strip()
    if not low:
        return ""
    m = re.search(r"\d{4}-\d{2}-\d{2}", low)
    if m:
        try:
            return date.fromisoformat(m.group(0)).isoformat()
        except ValueError:
            pass
    if "today" in low or "tonight" in low:
        return ref.isoformat()
    if "tomorrow" in low:
        return (ref + timedelta(days=1)).isoformat()
    if "next week" in low:
        return (ref + timedelta(days=7)).isoformat()
    for i, name in enumerate(_DAYS):
        if re.search(rf"\b{name}\b", low):
            ahead = (i - ref.weekday()) % 7 or 7
            return (ref + timedelta(days=ahead)).isoformat()
    return ""


def _ref_date(value: str) -> date:
    return date.fromisoformat(value) if value and value.strip() else date.today()


# ---------- mail / calendar readers ----------
def _read_ids() -> set[str]:
    """Same store as the email skill: sandbox/mail/.read.json lists the ids (file stems) marked read."""
    try:
        return set(json.loads((SANDBOX / "mail" / ".read.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _mails() -> list[dict]:
    out, read_ids = [], _read_ids()
    for path in sorted((SANDBOX / "mail").glob("*.eml")):
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        status = f"{msg.get('Status', '')}{msg.get('X-Status', '')}".upper()
        flagged = "R" in status or str(msg.get("X-Read", "")).lower() in ("1", "true", "yes")
        read = path.stem in read_ids or flagged
        try:
            sent = parsedate_to_datetime(msg["Date"]).date() if msg["Date"] else None
        except (TypeError, ValueError):
            sent = None
        out.append(
            {
                "file": path.name,
                "subject": str(msg.get("Subject", "")),
                "from": str(msg.get("From", "")),
                "body": text,
                "read": read,
                "date": sent,
            }
        )
    return out


def _events() -> list[dict]:
    path = SANDBOX / "calendar.ics"
    if not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n ", "")
    events, cur = [], None
    for line in raw.splitlines():
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            cur[key.split(";", 1)[0].upper()] = val
    out = []
    for e in events:
        start = e.get("DTSTART", "")
        try:
            day = datetime.strptime(start[:8], "%Y%m%d").date()
        except ValueError:
            continue
        hhmm = f"{start[9:11]}:{start[11:13]}" if "T" in start else "all day"
        out.append({"day": day, "time": hhmm, "summary": e.get("SUMMARY", "(no title)")})
    return sorted(out, key=lambda e: (e["day"], e["time"]))


# ---------- tools ----------
def add_task(text: str, due: str = "", source: str = "") -> str:
    """Add a task to the to-do list.

    Args:
        text: What needs doing, e.g. "Send the signed lease to Anna".
        due: Due date as YYYY-MM-DD or words like "friday" or "tomorrow"; empty for none.
        source: Where the task came from, e.g. "mail:lease.eml"; empty for none.
    """
    text = " ".join(text.split()).replace("(", "[").replace(")", "]")
    if not text:
        return "error: empty task"
    items = _load()
    if any(t["text"].lower() == text.lower() and not t["done"] for t in items):
        return f"already on the list: {text}"
    due_iso = _parse_day(due, date.today()) if due else ""
    items.append({"done": False, "text": text, "due": due_iso, "source": source.replace(")", "")})
    _save(items)
    return f"added: {text}" + (f" (due {due_iso})" if due_iso else "")


def list_tasks(filter: str = "open") -> str:
    """List tasks from the to-do list.

    Args:
        filter: "open" (default), "done", "all", "overdue", "today", "week", or any word to search for.
    """
    items, today = _load(), date.today()
    f = (filter or "open").lower().strip()

    def keep(t: dict) -> bool:
        due = date.fromisoformat(t["due"]) if t["due"] else None
        if f == "all":
            return True
        if f == "done":
            return t["done"]
        if t["done"]:
            return False
        if f == "open":
            return True
        if f == "overdue":
            return bool(due and due < today)
        if f == "today":
            return bool(due and due <= today)
        if f == "week":
            return bool(due and due <= today + timedelta(days=7))
        return f in t["text"].lower() or f in t["source"].lower()

    shown = [t for t in items if keep(t)]
    if not shown:
        return f"no {f} tasks"
    shown.sort(key=lambda t: t["due"] or "9999")
    return "\n".join(_fmt(t) for t in shown)


def complete_task(text: str) -> str:
    """Mark a task done.

    Args:
        text: The task's text, or a distinctive part of it.
    """
    items, needle = _load(), text.lower().strip()
    hits = [t for t in items if not t["done"] and needle and needle in t["text"].lower()]
    if not hits:
        return f"no open task matches '{text}'"
    if len(hits) > 1:
        exact = [t for t in hits if t["text"].lower() == needle]
        if len(exact) != 1:
            return "several tasks match, be more specific: " + "; ".join(t["text"] for t in hits)
        hits = exact
    hits[0]["done"] = True
    _save(items)
    return f"done: {hits[0]['text']}"


def tasks_from_inbox() -> str:
    """Turn requests and deadlines in unread emails into tasks on the to-do list."""
    added = []
    for m in _mails():
        if m["read"]:
            continue
        ref = m["date"] or date.today()
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", m["body"]):
            sentence = sentence.strip(" -*>\t")
            if len(sentence) < 8 or not _REQUEST.search(sentence):
                continue
            # fragments: "Please transfer to:", label lines like "Due date: 18 December 2026"
            if sentence.endswith(":") or re.match(r"^[A-Z][\w /.-]{0,30}:\s", sentence):
                continue
            text = sentence if len(sentence) <= 120 else sentence[:117] + "..."
            due = _parse_day(sentence, ref) or _parse_day(m["subject"], ref)
            result = add_task(text, due, f"mail:{m['file']}")
            if result.startswith("added"):
                added.append(result[len("added: ") :])
    if not added:
        return "no new requests or deadlines in unread mail"
    return f"{len(added)} task(s) added from the inbox:\n" + "\n".join(f"- {a}" for a in added)


def daily_briefing(date: str = "") -> str:
    """A short spoken-style briefing for one day: events, tasks due, bills due, new mail. Call this first, once, for
    "what needs my attention today?" / "what's on today?": it already covers the inbox, so don't read mails one by one.

    Args:
        date: The day as YYYY-MM-DD; empty for today.
    """
    try:
        day = _ref_date(date)
    except ValueError:
        return "error: date must be YYYY-MM-DD"
    events = [e for e in _events() if e["day"] == day]
    open_tasks = [t for t in _load() if not t["done"]]
    due = [t for t in open_tasks if t["due"] and t["due"] <= day.isoformat()]
    soon = (day + timedelta(days=7)).isoformat()
    bills = [t for t in open_tasks if _BILL.search(t["text"]) and t["due"] and t["due"] <= soon]
    unread = [m for m in _mails() if not m["read"]]
    bills += [
        {"text": m["subject"], "due": ""}
        for m in unread
        if _BILL.search(m["subject"]) and not any(m["file"] in t["source"] for t in open_tasks)
    ]

    def n(count: int, word: str) -> str:
        return f"{count} {word}{'' if count == 1 else 's'}"

    para = (
        f"Good morning. For {day.strftime('%A, %B %d').replace(' 0', ' ')} you have {n(len(events), 'event')}, "
        f"{n(len(due), 'task')} due, {n(len(bills), 'bill')} coming up and {n(len(unread), 'new email')}."
    )
    if events:
        para += f" First up: {events[0]['summary']} at {events[0]['time']}."
    bullets = [f"- {e['time']} {e['summary']}" for e in events]
    bullets += [f"- task: {t['text']}" + (" (overdue)" if t["due"] < day.isoformat() else "") for t in due]
    bullets += [f"- bill: {b['text']}" + (f" (due {b['due']})" if b["due"] else "") for b in bills]
    bullets += [f"- mail: {m['subject']} ({m['from']})" for m in unread[:5]]
    return para + ("\n" + "\n".join(bullets) if bullets else "")


def weekly_review() -> str:
    """Review the week: tasks done, still open, overdue, due in the next 7 days, and next week's events."""
    today, items = date.today(), _load()
    done = [t for t in items if t["done"]]
    open_ = [t for t in items if not t["done"]]
    overdue = [t for t in open_ if t["due"] and t["due"] < today.isoformat()]
    nxt = (today + timedelta(days=7)).isoformat()
    upcoming = [t for t in open_ if t["due"] and today.isoformat() <= t["due"] <= nxt]
    events = [e for e in _events() if today <= e["day"] <= today + timedelta(days=7)]
    lines = [f"Weekly review: {len(done)} done, {len(open_)} open, {len(overdue)} overdue."]
    lines += [f"- overdue: {t['text']} (was due {t['due']})" for t in overdue]
    lines += [f"- due soon: {t['text']} ({t['due']})" for t in upcoming]
    lines += [f"- event: {e['day'].isoformat()} {e['time']} {e['summary']}" for e in events]
    lines += [f"- done: {t['text']}" for t in done[-5:]]
    return "\n".join(lines)


TOOLS = [add_task, list_tasks, complete_task, tasks_from_inbox, daily_briefing, weekly_review]
RISK = {"add_task": "prepare", "complete_task": "prepare", "tasks_from_inbox": "prepare"}
