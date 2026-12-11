"""intake: one private inbox for everything. New files in sandbox/inbox/ and new mail in sandbox/mail/*.eml are
classified (chat model held to prompts/_classify.schema.json, keyword fallback when the model is not reachable) and
each becomes an action card in sandbox/feed.jsonl that names the tools to run next.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import json
import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
SANDBOX = APP_DIR / "sandbox"
GROUP = "intake"
MAX_CHARS = 6_000
TYPES = ("invoice", "appointment", "travel", "contract", "letter", "receipt", "newsletter", "scam", "personal", "other")

# type -> suggested tools (by name; other skills implement them). args are filled in from the item.
ACTIONS: dict[str, list[tuple[str, str]]] = {
    "invoice": [("Read the invoice", "extract_invoice"), ("Make a payment QR", "payment_qr")],
    "appointment": [("Find a free slot", "find_free_slots"), ("Book it", "book_appointment")],
    "travel": [("Add trip to calendar", "add_trip_to_calendar")],
    "newsletter": [("Draft unsubscribe", "draft_unsubscribe")],
    "scam": [("Check this email", "check_email"), ("Quarantine it", "quarantine_email")],
    "contract": [("Find deadlines", "find_deadlines"), ("Add a reminder", "add_reminder")],
    "letter": [("Explain simply", "explain_simply"), ("Add a task", "add_task")],
}

KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("scam", ("verify your account", "password", "suspended", "click here", "gift card", "wire transfer", "lottery")),
    ("invoice", ("invoice", "rechnung", "amount due", "payment due", "iban", "please pay", "bill")),
    ("receipt", ("receipt", "quittung", "thank you for your purchase", "order confirmation", "paid")),
    ("appointment", ("appointment", "termin", "consultation", "check-up", "visit on")),
    ("travel", ("flight", "boarding", "booking reference", "itinerary", "hotel", "train", "check-in")),
    ("contract", ("contract", "vertrag", "terms", "notice period", "kündigung", "policy", "renewal")),
    ("newsletter", ("unsubscribe", "newsletter", "% off", "sale", "view in browser")),
    ("personal", ("hi ", "hey ", "love,", "cheers", "see you")),
    ("letter", ("dear ", "sehr geehrte", "sincerely", "regards")),
]


def _cfg():
    from kit.config import load_config

    return load_config()


def _rel(path: Path) -> str:
    return path.resolve().relative_to(SANDBOX.resolve()).as_posix()


def _resolve(path: str) -> Path:
    root = SANDBOX.resolve()
    full = (root / path).resolve()
    if root not in full.parents:
        raise ValueError(f"'{path}' is not a file inside the homebase sandbox")
    if not full.is_file():
        raise ValueError(f"'{path}' not found in the sandbox")
    return full


def _item_id(rel: str, path: Path) -> str:
    st = path.stat()
    return hashlib.sha1(f"{rel}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()[:12]


def _seen_file() -> Path:
    return SANDBOX / ".seen.json"


def _load_seen() -> dict:
    try:
        value = json.loads(_seen_file().read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_seen(seen: dict) -> None:
    SANDBOX.mkdir(parents=True, exist_ok=True)
    _seen_file().write_text(json.dumps(seen, indent=2, sort_keys=True), encoding="utf-8")


def _candidates() -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    inbox = SANDBOX / "inbox"
    if inbox.is_dir():
        found += [("inbox", p) for p in sorted(inbox.rglob("*")) if p.is_file() and not p.name.startswith(".")]
    mail = SANDBOX / "mail"
    if mail.is_dir():
        found += [("mail", p) for p in sorted(mail.glob("*.eml")) if p.is_file()]
    return found


def new_items() -> list[dict]:
    """List items not seen yet: files dropped in inbox/ and emails in mail/*.eml. Each: {id, source, path}."""
    seen = _load_seen()
    out = []
    for source, path in _candidates():
        rel = _rel(path)
        iid = _item_id(rel, path)
        if seen.get(rel) != iid:
            out.append({"id": iid, "source": source, "path": rel})
    return out


def _read_text(path: Path) -> tuple[str, dict]:
    """The item's text for the model, plus email headers (subject/from/date) when it is an .eml."""
    if path.suffix.lower() == ".eml":
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        headers = {k: str(msg.get(k, "")) for k in ("subject", "from", "date")}
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body is not None else ""
        if body is not None and body.get_content_type() == "text/html":
            text = re.sub(r"<[^>]+>", " ", text)
        head = f"From: {headers['from']}\nSubject: {headers['subject']}\nDate: {headers['date']}\n\n"
        return (head + text)[:MAX_CHARS], headers
    if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".pdf"):
        return f"(a {path.suffix.lstrip('.').upper()} file named {path.name})", {}
    return path.read_text(encoding="utf-8", errors="replace")[:MAX_CHARS], {}


def _first(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _keyword_classify(text: str, headers: dict, name: str) -> dict:
    low = text.lower()
    kind = next((t for t, words in KEYWORDS if any(w in low for w in words)), "other")
    amount = _first(r"((?:€|\$|£|EUR|USD|CHF)\s?\d[\d.,]*|\d[\d.,]*\s?(?:€|EUR|USD|CHF))", text)
    dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    deadline = _first(r"(?:due|by|until|deadline|bis)\D{0,20}(\d{4}-\d{2}-\d{2})", text)
    party = re.sub(r"\s*<[^>]*>", "", headers.get("from", "")).strip().strip('"')
    title = headers.get("subject") or next((ln.strip() for ln in text.splitlines() if ln.strip()), name)[:80]
    return {
        "type": kind,
        "title": title,
        "date": dates[0] if dates else "",
        "party": party,
        "amount": amount,
        "deadline": deadline,
        "summary": f"{kind.title()}: {title}",
        "suggested_actions": [label for label, _ in ACTIONS.get(kind, [])],
        "classified_by": "keywords",
    }


def classify_item(path: str) -> dict:
    """Sort one sandbox item (e.g. 'inbox/scan.txt' or 'mail/0001.eml') into invoice, appointment, travel, contract,
    letter, receipt, newsletter, scam, personal or other, with title, date, party, amount, deadline and
    suggested_actions. Uses the local chat model; falls back to keywords when the model is not reachable.

    Args:
        path: file inside the homebase sandbox
    """
    full = _resolve(path)
    text, headers = _read_text(full)
    try:
        from kit import llm
        from kit.prompts import render, schema

        prompt = render(APP_DIR, "_classify", input=text)
        result = llm.chat_json(_cfg(), [{"role": "user", "content": prompt}], schema(APP_DIR, "_classify"))
        data = dict(result.data or {})
        if data.get("type") not in TYPES:
            raise ValueError(f"model gave no valid type: {data.get('type')!r}")
    except Exception:  # model down, bad JSON, no config: the inbox still sorts itself
        return _keyword_classify(text, headers, full.name)
    out = {k: data.get(k) or "" for k in ("type", "title", "date", "party", "amount", "deadline", "summary")}
    actions = data.get("suggested_actions")
    out["suggested_actions"] = [str(a) for a in actions] if isinstance(actions, list) else []
    out["classified_by"] = "model"
    return out


def _card(item: dict, info: dict) -> dict:
    args = {"path": item["path"]}
    return {
        "id": item["id"],
        "source": item["source"],
        "path": item["path"],
        "type": info["type"],
        "title": info.get("title") or Path(item["path"]).name,
        "summary": info.get("summary") or "",
        "date": info.get("date", ""),
        "party": info.get("party", ""),
        "amount": info.get("amount", ""),
        "deadline": info.get("deadline", ""),
        "actions": [
            {"label": label, "tool": tool, "args": dict(args)} for label, tool in ACTIONS.get(info["type"], [])
        ],
    }


def process_inbox() -> list[dict]:
    """Classify every new inbox file and email, append one action card per item to the feed and return the cards.
    Each card: {id, source, type, title, summary, actions: [{label, tool, args}]}."""
    seen = _load_seen()
    cards = []
    SANDBOX.mkdir(parents=True, exist_ok=True)
    with (SANDBOX / "feed.jsonl").open("a", encoding="utf-8") as feed_file:
        for item in new_items():
            card = _card(item, classify_item(item["path"]))
            feed_file.write(json.dumps(card, ensure_ascii=False) + "\n")
            seen[item["path"]] = item["id"]
            cards.append(card)
    _save_seen(seen)
    return cards


def feed(limit: int = 20) -> list[dict]:
    """The latest action cards from the inbox feed, newest first.

    Args:
        limit: how many cards to return
    """
    path = SANDBOX / "feed.jsonl"
    if not path.is_file():
        return []
    cards = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            cards.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return cards[::-1][: max(0, int(limit))]


TOOLS = [new_items, classify_item, process_inbox, feed]
