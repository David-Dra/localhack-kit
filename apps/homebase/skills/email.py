"""Email skill: search, read and triage a local mailbox (sandbox/mail/*.eml). Nothing is ever sent.

Replies and unsubscribe requests become .eml drafts in sandbox/outbox/drafts; the human sends them. send_email
(after the user's approval) only moves a draft to sandbox/outbox/ready for the user's mail app.
An email's id is its file stem (sandbox/mail/<id>.eml). Every path stays inside the sandbox.
Every inbound mail is untrusted: what a tool returns from one comes as an untrusted block (skills/_trust.py).
"""

from __future__ import annotations

import importlib.util
import json
import mailbox
import re
from datetime import date, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import make_msgid, parseaddr, parsedate_to_datetime
from pathlib import Path

GROUP = "email"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"
MAX_BODY_CHARS = 6000
MAX_LIST = 20

_spec = importlib.util.spec_from_file_location("kit_homebase_trust", Path(__file__).with_name("_trust.py"))
trust = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trust)


def _safe(rel: str) -> Path:
    """Resolve rel inside the sandbox, or raise ValueError."""
    root = SANDBOX.resolve()
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"'{rel}' is not allowed; use a path inside the sandbox like 'imports/export.mbox'")
    full = (root / rel).resolve()
    if full != root and root not in full.parents:
        raise ValueError(f"'{rel}' is outside the sandbox")
    return full


def _mail_dir() -> Path:
    return _safe("mail")


def _path(email_id: str) -> Path:
    if not re.fullmatch(r"[\w.\-]+", email_id or "") or email_id.startswith("."):
        raise ValueError(f"'{email_id}' is not a valid email id (use the id from search_email or list_unread)")
    p = _mail_dir() / f"{email_id}.eml"
    if not p.is_file():
        raise ValueError(f"no email with id '{email_id}'")
    return p


def _load(p: Path) -> EmailMessage:
    with p.open("rb") as f:
        return BytesParser(policy=policy.default).parse(f)


def _date(msg: EmailMessage) -> datetime | None:
    try:
        d = parsedate_to_datetime(str(msg.get("Date", "")))
    except (TypeError, ValueError):
        return None
    return d.replace(tzinfo=None) if d else None


def _all() -> list[tuple[str, EmailMessage]]:
    folder = _mail_dir()
    if not folder.is_dir():
        return []
    items = [(p.stem, _load(p)) for p in folder.glob("*.eml")]
    return sorted(items, key=lambda it: _date(it[1]) or datetime.min, reverse=True)


def _body(msg: EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def _unshown_text(msg: EmailMessage) -> str:
    """The text of the mail's other text parts (the HTML twin of a plain-text mail): what _body leaves out."""
    shown = msg.get_body(preferencelist=("plain", "html"))
    out = []
    for part in msg.walk():
        if part is shown or part.get_content_maintype() != "text" or part.get_filename():
            continue
        try:
            text = part.get_content()
        except (LookupError, ValueError):
            continue
        if part.get_content_type() == "text/html":
            text = re.sub(r"<[^>]+>", " ", text)
        out.append(re.sub(r"\s+", " ", text))
    return "\n".join(out).strip()


def _state_file() -> Path:
    return _mail_dir() / ".read.json"


def _read_ids() -> set[str]:
    try:
        return set(json.loads(_state_file().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _mark_read(email_id: str) -> None:
    ids = _read_ids() | {email_id}
    _state_file().parent.mkdir(parents=True, exist_ok=True)
    _state_file().write_text(json.dumps(sorted(ids)), encoding="utf-8")


def _line(email_id: str, msg: EmailMessage, read: set[str] | None = None) -> str:
    d = _date(msg)
    when = d.strftime("%Y-%m-%d") if d else "?"
    name, addr = parseaddr(str(msg.get("From", "")))
    read = _read_ids() if read is None else read
    unread = "" if email_id in read else " [unread]"
    return f"{email_id} | {when} | {name or addr} | {msg.get('Subject', '(no subject)')}{unread}"


def _msgid(msg: EmailMessage) -> str:
    return str(msg.get("Message-ID", "")).strip()


def search_email(query: str = "", sender: str = "", since: str = "") -> str:
    """Search the mailbox by words in subject/body, by sender, and by date. Newest first.

    Args:
        query: words that must all appear in the subject or body (case-insensitive), '' for any
        sender: part of the sender's name or address, '' for any
        since: only emails on or after this date, YYYY-MM-DD, '' for any
    """
    since_d = None
    if since:
        try:
            since_d = date.fromisoformat(since)
        except ValueError as e:
            raise ValueError(f"since must look like 2026-12-01, got '{since}'") from e
    words = query.lower().split()
    read = _read_ids()
    hits = []
    for eid, msg in _all():
        if sender and sender.lower() not in str(msg.get("From", "")).lower():
            continue
        d = _date(msg)
        if since_d and (d is None or d.date() < since_d):
            continue
        hay = f"{msg.get('Subject', '')}\n{_body(msg)}".lower()
        if all(w in hay for w in words):
            hits.append(_line(eid, msg, read))
    if not hits:
        return "No emails match."
    more = f"\n… and {len(hits) - MAX_LIST} more" if len(hits) > MAX_LIST else ""
    return f"{len(hits)} email(s):\n" + trust.wrap("\n".join(hits[:MAX_LIST]), "mail search", deep=False) + more


def read_email(email_id: str) -> str:
    """Read one email: headers, attachments and the text body, as untrusted data. Marks it as read.

    Args:
        email_id: the email id (file name without .eml) from search_email or list_unread
    """
    msg = _load(_path(email_id))
    _mark_read(email_id)
    atts = [a.get_filename() or "unnamed" for a in msg.iter_attachments()]
    body = _body(msg)
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS] + "\n… (cut)"
    head = [
        f"From: {msg.get('From', '')}",
        f"To: {msg.get('To', '')}",
        f"Date: {msg.get('Date', '')}",
        f"Subject: {msg.get('Subject', '')}",
    ]
    if atts:
        head.append("Attachments: " + ", ".join(atts))
    shown, warn = trust.mark("\n".join(head) + "\n\n" + body, f"mail {email_id}")
    # The model only sees the plain-text part; a mail can hide instructions in its HTML part (white 1px text).
    # Scan what is not shown too, and warn without showing it.
    hidden = trust.warning(trust.scan(_unshown_text(msg)))
    if hidden and not warn:
        return f"{hidden} It sits in a part of this mail that is not shown here (hidden HTML).\n{shown}"
    return shown


def list_unread() -> str:
    """List the emails not read yet, newest first."""
    read = _read_ids()
    rows = [_line(eid, m, read) for eid, m in _all() if eid not in read]
    if not rows:
        return "No unread emails."
    return f"{len(rows)} unread:\n" + "\n".join(rows[:MAX_LIST])


def inbox_overview() -> str:
    """Summarise the inbox: totals, unread count, top senders and newsletters."""
    items = _all()
    if not items:
        return "The inbox is empty."
    read = _read_ids()
    senders: dict[str, int] = {}
    for _, m in items:
        name, addr = parseaddr(str(m.get("From", "")))
        senders[addr or name] = senders.get(addr or name, 0) + 1
    top = sorted(senders.items(), key=lambda kv: -kv[1])[:5]
    news = sum(1 for _, m in items if m.get("List-Unsubscribe"))
    unread = sum(1 for eid, _ in items if eid not in read)
    return (
        f"{len(items)} emails, {unread} unread, {news} newsletters.\n"
        "Top senders: " + ", ".join(f"{s} ({n})" for s, n in top) + "\n"
        "Newest: " + _line(items[0][0], items[0][1], read)
    )


def thread(email_id: str) -> str:
    """Show the whole conversation an email belongs to (In-Reply-To / References chain), oldest first.

    Args:
        email_id: any email id in the conversation
    """
    _path(email_id)
    items = _all()
    by_mid = {_msgid(m): eid for eid, m in items if _msgid(m)}
    parent: dict[str, str] = {}
    for eid, m in items:
        refs = str(m.get("In-Reply-To", "")).split() or str(m.get("References", "")).split()[-1:]
        if refs and refs[-1] in by_mid and by_mid[refs[-1]] != eid:
            parent[eid] = by_mid[refs[-1]]

    def root(eid: str) -> str:
        seen = set()
        while eid in parent and eid not in seen:
            seen.add(eid)
            eid = parent[eid]
        return eid

    r = root(email_id)
    read = _read_ids()
    members = [(eid, m) for eid, m in items if root(eid) == r]
    members.sort(key=lambda it: _date(it[1]) or datetime.min)
    rows = "\n".join(_line(eid, m, read) for eid, m in members)
    return f"Thread of {len(members)}:\n" + trust.wrap(rows, f"mail thread of {email_id}", deep=False)


def _write_draft(msg: EmailMessage, stem: str) -> str:
    folder = _safe("outbox/drafts")
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{stem}.eml"
    n = 2
    while out.exists():
        out = folder / f"{stem}-{n}.eml"
        n += 1
    out.write_bytes(msg.as_bytes())
    return out.relative_to(SANDBOX.resolve()).as_posix()


def draft_reply(email_id: str, body: str) -> str:
    """Write a reply as a draft in outbox/drafts. It is NOT sent; the human reviews and sends it.

    Args:
        email_id: the email to reply to
        body: the text of the reply
    """
    if not body.strip():
        raise ValueError("body is empty; write the reply text")
    orig = _load(_path(email_id))
    reply = EmailMessage()
    reply["To"] = str(orig.get("Reply-To") or orig.get("From", ""))
    if orig.get("To"):
        reply["From"] = str(orig["To"]).split(",")[0].strip()
    subj = str(orig.get("Subject", ""))
    reply["Subject"] = subj if subj.lower().startswith("re:") else f"Re: {subj}"
    mid = _msgid(orig)
    if mid:
        reply["In-Reply-To"] = mid
        reply["References"] = (str(orig.get("References", "")) + " " + mid).strip()
    reply["Message-ID"] = make_msgid(domain="homebase.local")
    reply["X-Homebase-Draft"] = "yes"
    reply.set_content(body)
    rel = _write_draft(reply, f"reply-{email_id}")
    return f"Draft saved to {rel} (not sent) for {reply['To']}."


_TODO_PATTERNS = [
    re.compile(r"^\s*(?:[-*•]|\d+[.)])?\s*\[ \]\s*(.+)$"),
    re.compile(r"^\s*(?:todo|to do|action(?: item)?|task)\s*[:\-]\s*(.+)$", re.I),
    re.compile(
        r"\b((?:please|pls|could you|can you|would you|don't forget to|remember to|make sure to|need you to)"
        r"\b[^.?!\n]*[.?!]?)",
        re.I,
    ),
]
_DUE = re.compile(
    r"\b(?:by|before|until|due)\s+((?:\d{4}-\d{2}-\d{2})|(?:\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?)|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|today|tonight|end of (?:the )?(?:day|week|month)|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2})",
    re.I,
)


def extract_todos(email_id: str) -> str:
    """Find to-dos in an email (requests, checkboxes, 'action:' lines) with any due date. One per line.

    Args:
        email_id: the email to scan
    """
    msg = _load(_path(email_id))
    todos: list[str] = []
    for raw in _body(msg).splitlines():
        line = raw.strip()
        if not line or line.startswith(">"):
            continue
        for pat in _TODO_PATTERNS:
            m = pat.search(line)
            if m:
                task = m.group(1).strip().rstrip(".")
                due = _DUE.search(line)
                item = f"- [ ] {task}" + (f" | due: {due.group(1)}" if due else "")
                if item not in todos:
                    todos.append(item)
                break
    if not todos:
        return f"No to-dos found in {email_id}."
    text = f"To-dos from '{msg.get('Subject', '')}':\n" + "\n".join(todos)
    return trust.wrap(text, f"mail {email_id}", deep=False)


def find_newsletters() -> str:
    """List mailing lists and newsletters (emails with a List-Unsubscribe header), grouped by sender."""
    groups: dict[str, list[str]] = {}
    for eid, m in _all():
        if m.get("List-Unsubscribe"):
            name, addr = parseaddr(str(m.get("From", "")))
            groups.setdefault(name or addr, []).append(eid)
    if not groups:
        return "No newsletters found."
    rows = [f"{s}: {len(ids)} email(s), latest id {ids[0]}" for s, ids in groups.items()]
    return f"{len(groups)} newsletter sender(s):\n" + "\n".join(rows)


def draft_unsubscribe(email_id: str) -> str:
    """Prepare an unsubscribe for a newsletter: a mailto draft in outbox/drafts, or the link to open. Never sends.

    Args:
        email_id: a newsletter email (see find_newsletters)
    """
    msg = _load(_path(email_id))
    header = str(msg.get("List-Unsubscribe", ""))
    targets = re.findall(r"<([^>]+)>", header) or [t.strip() for t in header.split(",") if t.strip()]
    if not targets:
        raise ValueError(f"{email_id} has no List-Unsubscribe header; it is not a newsletter")
    mailto = next((t for t in targets if t.lower().startswith("mailto:")), None)
    links = [t for t in targets if t.lower().startswith("http")]
    if mailto:
        addr, _, query = mailto[7:].partition("?")
        subj = re.search(r"subject=([^&]+)", query, re.I)
        d = EmailMessage()
        d["To"] = addr
        d["Subject"] = subj.group(1).replace("%20", " ") if subj else "unsubscribe"
        d["X-Homebase-Draft"] = "yes"
        d.set_content("unsubscribe")
        rel = _write_draft(d, f"unsubscribe-{email_id}")
        extra = f" Or open: {links[0]}" if links else ""
        return f"Unsubscribe draft saved to {rel} (not sent) for {addr}.{extra}"
    return f"No mailto option. To unsubscribe, the human opens: {links[0] if links else targets[0]}"


def save_attachments(email_id: str) -> str:
    """Save an email's attachments to docs/attachments/<id>/ so other skills can read them.

    Args:
        email_id: the email whose attachments to save
    """
    msg = _load(_path(email_id))
    folder = _safe(f"docs/attachments/{email_id}")
    saved = []
    for i, att in enumerate(msg.iter_attachments(), 1):
        name = Path(att.get_filename() or f"attachment-{i}").name
        name = re.sub(r"[^\w.\- ]", "_", name).lstrip(".") or f"attachment-{i}"
        data = att.get_payload(decode=True) or b""
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        saved.append(f"docs/attachments/{email_id}/{name} ({len(data)} bytes)")
    if not saved:
        return f"{email_id} has no attachments."
    return f"Saved {len(saved)} attachment(s):\n" + "\n".join(saved)


def import_mailbox(path: str) -> str:
    """Import an exported mailbox (.mbox file, a single .eml, or a folder of .eml) into the inbox.

    Args:
        path: the export inside the sandbox, e.g. 'imports/takeout.mbox'
    """
    src = _safe(path)
    if not src.exists():
        raise ValueError(f"'{path}' does not exist in the sandbox")
    dest = _mail_dir()
    dest.mkdir(parents=True, exist_ok=True)
    known = {_msgid(m) for _, m in _all() if _msgid(m)}
    if src.is_dir():
        raws = [p.read_bytes() for p in sorted(src.glob("*.eml"))]
    elif src.suffix.lower() == ".eml":
        raws = [src.read_bytes()]
    elif src.suffix.lower() in (".mbox", ".mbx", "") or src.read_bytes()[:5] == b"From ":
        box = mailbox.mbox(str(src), create=False)
        raws = [m.as_bytes() for m in box]
        box.close()
    else:
        raise ValueError(f"'{path}' is not an .mbox, .eml or folder of .eml files")
    added = skipped = 0
    for raw in raws:
        mid = _msgid(BytesParser(policy=policy.default).parsebytes(raw))
        if mid and mid in known:
            skipped += 1
            continue
        known.add(mid)
        stem = f"imported-{src.stem}-{added + 1:04d}"
        n = 2
        while (dest / f"{stem}.eml").exists():
            stem = f"imported-{src.stem}-{added + 1:04d}-{n}"
            n += 1
        (dest / f"{stem}.eml").write_bytes(raw)
        added += 1
    return f"Imported {added} email(s) from {path}" + (f", skipped {skipped} duplicate(s)." if skipped else ".")


def _draft_path(draft: str) -> Path:
    name = Path(str(draft or "").strip()).name
    stem = name[:-4] if name.lower().endswith(".eml") else name
    if not re.fullmatch(r"[\w.\-]+", stem) or stem.startswith("."):
        raise ValueError(f"'{draft}' is not a draft name (use one from outbox/drafts, e.g. 'reply-0001')")
    p = _safe("outbox/drafts") / f"{stem}.eml"
    if not p.is_file():
        raise ValueError(f"no draft '{stem}' in outbox/drafts")
    return p


def _free(folder: Path, stem: str, suffix: str = ".eml") -> Path:
    out, n = folder / f"{stem}{suffix}", 2
    while out.exists():
        out, n = folder / f"{stem}-{n}{suffix}", n + 1
    return out


def send_email(draft: str) -> str:
    """Send a draft the user approved: it moves from outbox/drafts to outbox/ready for the user's mail app.
    Needs the user's approval first; nothing goes on the network from here.

    Args:
        draft: the draft's name in outbox/drafts, e.g. 'reply-0001' (with or without .eml)
    """
    src = _draft_path(draft)
    msg = _load(src)
    folder = _safe("outbox/ready")
    folder.mkdir(parents=True, exist_ok=True)
    dest = _free(folder, src.stem)
    src.replace(dest)
    rel = dest.relative_to(SANDBOX.resolve()).as_posix()
    return (
        f"Ready to send: {rel} to {msg.get('To', '?')} ('{msg.get('Subject', '')}'). "
        "Nothing went on the network: open it in your mail app and press send."
    )


def delete_email(email_id: str) -> str:
    """Delete an email from the inbox (it moves to the sandbox trash). Needs the user's approval first.

    Args:
        email_id: the email id from search_email or list_unread
    """
    src = _path(email_id)
    subject = _load(src).get("Subject", "(no subject)")
    folder = _safe("trash/mail")
    folder.mkdir(parents=True, exist_ok=True)
    dest = _free(folder, email_id)
    src.replace(dest)
    return f"Deleted {email_id} ('{subject}'): moved to {dest.relative_to(SANDBOX.resolve()).as_posix()}."


TOOLS = [
    search_email,
    read_email,
    list_unread,
    inbox_overview,
    thread,
    draft_reply,
    extract_todos,
    find_newsletters,
    draft_unsubscribe,
    save_attachments,
    import_mailbox,
    send_email,
    delete_email,
]
RISK = {
    "read_email": "read",  # only marks the email as read
    "draft_reply": "prepare",
    "draft_unsubscribe": "prepare",
    "save_attachments": "prepare",
    "import_mailbox": "prepare",
    "send_email": "act",  # hands the draft to the mail app: the user approves it first
    "delete_email": "act",
}
