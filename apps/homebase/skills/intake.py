"""intake: one private inbox for everything. New files in sandbox/inbox/ and new mail in sandbox/mail/*.eml are
classified (chat model held to prompts/_classify.schema.json, keyword fallback when the model is not reachable) and
each becomes an action card in sandbox/feed.jsonl that names the tools to run next.
An item's text is untrusted (skills/_trust.py): the model sees it as an untrusted block, and an item with text aimed
at an AI gets a `warning` on its result and card (the keyword fallback sorts a strongly flagged one as a scam).
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import importlib.util
import json
import re
import sys
from contextlib import nullcontext
from email.utils import parseaddr
from pathlib import Path

from kit import homebase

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

_spec = importlib.util.spec_from_file_location("kit_homebase_trust", Path(__file__).with_name("_trust.py"))
trust = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trust)


def _cfg():
    from kit.config import load_config

    return homebase.current_config() or load_config()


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
    suggested_actions. Uses the local chat model; falls back to keywords when the model is not reachable. An item
    with text aimed at an AI also gets a `warning`.

    Args:
        path: file inside the homebase sandbox
    """
    return _classify_item(path)


def _classify_item(path: str, *, capture_evidence: bool = False, cfg=None) -> dict:
    full = _resolve(path)
    text, headers = _read_text(full)
    flags = trust.scan(text)
    warn = trust.warning(flags)
    policy = homebase.module(APP_DIR.parent.parent, "handpicked_trust")
    verified = bool(policy and (capture_evidence or policy.enabled()))
    try:
        from kit import llm
        from kit.prompts import render, schema

        block = trust.mark(text, f"{full.parent.name} {full.name}", deep=False)[0]  # scanned just above
        prompt = render(APP_DIR, "_classify", input=block)
        cfg = cfg or _cfg()
        if verified and not capture_evidence:
            policy.require_local_classifier(cfg)
        with llm.direct_transport() if verified else nullcontext():
            result = llm.chat_json(cfg, [{"role": "user", "content": prompt}], schema(APP_DIR, "_classify"))
        data = dict(result.data or {})
        if data.get("type") not in TYPES:
            raise ValueError(f"model gave no valid type: {data.get('type')!r}")
    except Exception as error:  # model down, bad JSON, no config: the inbox still sorts itself
        if capture_evidence:
            raise ValueError(f"{path}: local classifier failed.") from error
        out = _keyword_classify(text, headers, full.name)
        if any(f["severity"] == "high" for f in flags):
            out.update(type="scam", suggested_actions=[label for label, _ in ACTIONS["scam"]])
            out["summary"] = f"Scam: {out['title']}"
        return {**out, "warning": warn} if warn else out
    out = {k: data.get(k) or "" for k in ("type", "title", "date", "party", "amount", "deadline", "summary")}
    actions = data.get("suggested_actions")
    out["suggested_actions"] = [str(a) for a in actions] if isinstance(actions, list) else []
    out["classified_by"] = "model"
    if warn:
        out["warning"] = warn
    if (
        verified
        and not result.route
        and result.schema == "enforced"
        and result.backend != "cloud"
        and result.reported_model == result.model == cfg.models.get("chat")
    ):
        try:
            out["classification_model"] = result.model
            out["classifier_signature"] = policy.classifier_signature(cfg)
        except OSError:
            pass
    return out


def _skill_modules() -> dict:
    """Every other homebase skill module, loaded by file path like apps/homebase/tools.py (shared via sys.modules)."""
    mods = {}
    for path in sorted((APP_DIR / "skills").glob("*.py")):
        if path.name.startswith("_") or path.stem == "intake":
            continue
        name = f"kit_homebase_skill_{path.stem}"
        module = sys.modules.get(name)
        if module is None:
            try:
                spec = importlib.util.spec_from_file_location(name, path)
                module = importlib.util.module_from_spec(spec)
                sys.modules[name] = module
                spec.loader.exec_module(module)
            except Exception:  # noqa: BLE001 - a broken skill is skipped, like in tools.py
                sys.modules.pop(name, None)
                continue
        mods[path.stem] = module
    return mods


def _find_tool(name: str):
    for module in _skill_modules().values():
        for fn in getattr(module, "TOOLS", []):
            if fn.__name__ == name:
                return fn
    raise ValueError(f"no homebase tool called '{name}'")


def _risk(name: str) -> str:
    """The tool's risk tier from its module's RISK table (tools.py's rule: missing = read, unknown = act)."""
    for module in _skill_modules().values():
        if any(fn.__name__ == name for fn in getattr(module, "TOOLS", [])):
            tier = (getattr(module, "RISK", {}) or {}).get(name, "read")
            return tier if tier in ("read", "prepare", "act", "blocked") else "act"
    return "read"


def _invoice_fields(item: dict) -> tuple[dict, bool]:
    """payee/iban/amount/reference/bic for payment_qr, read with the money skill's invoice parser."""
    money = _skill_modules().get("money")
    info = {}
    if money is not None:
        try:
            info = money._parse(money._text_of(_resolve(item["path"])))
        except Exception:  # noqa: BLE001 - an unreadable invoice still gets a card
            info = {}
    try:
        amount = float(info.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return {
        "payee": str(info.get("payee", "")),
        "iban": str(info.get("iban") or info.get("iban_invalid") or ""),
        "amount": amount,
        "reference": str(info.get("reference", "")),
        "bic": str(info.get("bic", "")),
    }, bool(info.get("iban_invalid"))


def _action_args(tool: str, item: dict, card: dict) -> dict:
    """Arguments matching the real signature of `tool` for this item."""
    path = item["path"]
    is_mail = item["source"] == "mail" and path.endswith(".eml")
    email_id = Path(path).stem
    source = email_id if is_mail else path
    if tool == "extract_invoice":
        return {"source": source}
    if tool in ("draft_unsubscribe", "add_trip_to_calendar"):
        return {"email_id": email_id}
    if tool in ("check_email", "quarantine_email"):
        return {"id": email_id}
    if tool == "find_deadlines":
        return {"path": path}
    if tool == "add_reminder":
        return {"event": card["title"]}
    if tool == "explain_simply":
        if is_mail or path.startswith("docs/"):
            return {"source": source}
        try:  # language.load_source reads mail/ and docs/ only; an inbox file goes in as its text
            text, _ = _read_text(_resolve(path))
        except (OSError, ValueError):
            text = path
        return {"source": text}
    if tool == "add_task":
        return {"text": card["title"], "due": card.get("deadline", ""), "source": f"{item['source']}:{path}"}
    if tool == "find_free_slots":
        return {"duration_minutes": 30}
    if tool == "book_appointment":
        sender = ""
        if is_mail:
            try:
                _, headers = _read_text(_resolve(path))
                sender = parseaddr(headers.get("from", ""))[1]
            except (OSError, ValueError):
                sender = ""
        return {"title": card["title"], "with_email": sender}
    return {"path": path}


def _card(item: dict, info: dict) -> dict:
    card = {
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
    }
    if info.get("warning"):
        card["warning"] = info["warning"]
    for key in ("classification_model", "classifier_signature"):
        if key in info:
            card[key] = info[key]
    fields, invalid_iban = _invoice_fields(item) if card["type"] in ("invoice", "scam") else ({}, False)
    if invalid_iban:
        card["invalid_iban"] = True
    card["actions"] = [
        {"label": label, "tool": tool, "args": fields if tool == "payment_qr" else _action_args(tool, item, card)}
        for label, tool in ACTIONS.get(info["type"], [])
        if tool != "payment_qr" or not invalid_iban
    ]
    return card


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


def _read_feed() -> list[dict]:
    path = SANDBOX / "feed.jsonl"
    if not path.is_file():
        return []
    cards = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            cards.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return cards


def feed(limit: int = 20) -> list[dict]:
    """The latest action cards from the inbox feed, newest first.

    Args:
        limit: how many cards to return
    """
    return _read_feed()[::-1][: max(0, int(limit))]


def run_action(card_id: str, index: int) -> dict:
    """Run one suggested action of a feed card (the tool it names, with the card's args) and record the outcome on
    the card in the feed: status 'done' or 'failed' plus the result text. An action whose tool needs the user's
    approval (risk 'act') or never runs (risk 'blocked') is not run here: status 'needs_approval' or 'refused'.

    Args:
        card_id: the card's id from feed or process_inbox
        index: which action of the card to run, 0 for the first
    """
    cards = _read_feed()
    card = next((c for c in reversed(cards) if c.get("id") == card_id), None)
    if card is None:
        raise ValueError(f"no card with id '{card_id}' in the feed")
    actions = card.get("actions") or []
    i = int(index)
    if not 0 <= i < len(actions):
        raise ValueError(f"card '{card_id}' has no action {i} (it has {len(actions)})")
    action = actions[i]
    risk = _risk(str(action.get("tool", "")))
    root = APP_DIR.parent.parent
    policy = homebase.module(root, "handpicked_trust")
    if risk != "blocked" and policy and policy.enabled():
        try:
            cfg = homebase.current_config()
            path = card["path"]
            unchanged = _item_id(path, _resolve(path)) == card_id
            permitted = unchanged and risk != "act" and policy.permits(card, cfg, SANDBOX)
        except (KeyError, OSError, TypeError, ValueError):
            permitted = False
        if not permitted:
            queue = homebase.module(root, "approvals")
            if queue is None:
                raise ValueError("The Homebase approval queue is unavailable.")
            approval = queue.request(action["tool"], action.get("args") or {}, "", source_card=(card_id, i))
            return {
                "card": card_id,
                "tool": action["tool"],
                "status": approval["status"],
                "result": approval["result"]
                or (
                    "Review this action in the approval queue."
                    if approval["status"] in queue.OPEN
                    else f"Approval request {approval['status']}."
                ),
                "approval": approval["id"],
            }
    if risk == "blocked":
        status, result = "refused", f"{action['tool']} is blocked in Homebase and never runs."
    elif risk == "act":
        tool = action["tool"]
        status, result = "needs_approval", f"{tool} needs the user's approval: call {tool} itself so it is approved."
    else:
        try:
            out = _find_tool(action["tool"])(**(action.get("args") or {}))
            status = "done"
            result = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
        except Exception as e:  # noqa: BLE001 - the failure goes on the card for the user to see
            status, result = "failed", f"{type(e).__name__}: {e}"
    action["status"], action["result"] = status, result
    text = "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cards)
    (SANDBOX / "feed.jsonl").write_text(text, encoding="utf-8")
    return {"card": card_id, "tool": action["tool"], "status": status, "result": result}


TOOLS = [new_items, classify_item, process_inbox, feed, run_action]
RISK = {"process_inbox": "prepare", "run_action": "prepare"}  # run_action itself refuses act and blocked tools
