"""Homebase heartbeat: the proactive side of the app. run_check() looks over the sandbox (new mail and inbox files,
deadlines, bills, the calendar, quiet threads, return windows, warranties, check-ups, suspicious mail) and appends
only the notifications it has not raised before to sandbox/notifications.jsonl. briefing() turns the same findings
into a daily briefing. Pure functions: the server or a scheduler decides when to call them.

The checks reuse the skill modules in skills/*.py, loaded by file path under the same module names as tools.py, so
they share one copy (and one SANDBOX) with the agent's tools.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import importlib.util
import json
import logging
import re
import sys
import threading
from datetime import date, datetime, time, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo

APP_DIR = Path(__file__).resolve().parent
SKILLS = APP_DIR / "skills"
SANDBOX = APP_DIR / "sandbox"
TZ = ZoneInfo("Europe/Berlin")

KINDS = ("new_item", "deadline", "bill", "conflict", "event", "quiet_thread", "return", "warranty", "checkup", "scam")
DEADLINE_DAYS = 3  # documents and tasks due within this many days
BILL_DAYS = 7  # invoices due within this many days
WINDOW_DAYS = 14  # return windows and warranties ending within this many days
QUIET_DAYS = 5  # a thread waiting on the owner's reply for longer than this
QUIET_MAX_DAYS = 14  # ... but not longer than this: an older unanswered thread is history, not something waiting
COMING_DAYS = 7  # the briefing's "Coming up" horizon
BRIEF_MAX = 6  # items shown per briefing section; the rest is counted in the section's "more"
SCAM_SCORE = 3  # security._analyse score from which a mail is suspicious (6 = phishing)

_LOCK = threading.Lock()
_log = logging.getLogger(__name__)

_BILL_WORDS = re.compile(r"invoice|\bbill\b|rechnung|amount due|payment due|please pay", re.I)
_ASKS = re.compile(
    r"\?|please (?:confirm|reply|let me know|get back)|let me know|reply with|confirm by|rsvp|can you|could you", re.I
)
# Role addresses of shops and services: their questions ("Not the right fit?") are not a reply owed.
_AUTOMATED = re.compile(
    r"^(?:no-?reply|do-?not-?reply|mailer-daemon|notifications?|alerts?|orders?|billing|bookings?|accounts?|members|"
    r"offers|news|newsletters?|deals|info|support|hello|service|sales|shop|stay|winner|donate|letters)@",
    re.I,
)
# A return window ("return it by", "returns within 30 days"), not "please return the signed slip".
_RETURN = re.compile(
    r"\breturns?(?: it| them| the (?:item|order|parcel|goods))?\s+(?:by|until|before|within)\b|return window|"
    r"rückgabe|widerruf",
    re.I,
)
# Invoice, order and case numbers: HD-1109, FL-11-58840, BW-2026-108207, ELK-552190.
_NUMBER = re.compile(r"\b[A-Z]{2,4}-(?:[A-Z0-9]+-)*\d{3,}\b")
_DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_WEEKDAY_DATE = re.compile(
    r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+(\d{1,2})(?:st|nd|rd|th)?\.?\s+"
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+(\d{4}))?\b",
    re.I,
)
_WEEKDAY_WORD = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)


# ---------- plumbing ----------
def _cfg():
    from kit.config import load_config

    return load_config()


def _skill(name: str) -> ModuleType:
    """skills/<name>.py, loaded by path under tools.py's module name so the agent's tools and the heartbeat share it."""
    mod_name = f"kit_homebase_skill_{name}"
    module = sys.modules.get(mod_name)
    if module is None:
        spec = importlib.util.spec_from_file_location(mod_name, SKILLS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise
    return module


def _now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(TZ)
    return now.replace(tzinfo=TZ) if now.tzinfo is None else now.astimezone(TZ)


def _id(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def _finding(kind: str, key: str, title: str, body: str, when: str, source: str, priority: str = "normal") -> dict:
    return {
        "kind": kind,
        "key": key,
        "title": title,
        "body": body,
        "when": when,
        "source": source,
        "priority": priority,
    }


MailSnapshot = list[tuple[Path, email.message.EmailMessage]]
_PARSED: dict[Path, tuple[tuple[int, int], email.message.EmailMessage]] = {}  # path -> ((mtime_ns, size), message)


def _mails() -> MailSnapshot:
    """Every mail in the sandbox, parsed once per file version: one check reads the inbox about six times, and parsing
    ~160 mails each time made the briefing take seconds. A changed or new file is parsed again; callers only read."""
    folder = SANDBOX / "mail"
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.glob("*.eml")):
        try:
            st = p.stat()
            stamp = (st.st_mtime_ns, st.st_size)
            hit = _PARSED.get(p)
            if hit is None or hit[0] != stamp:
                if hit is not None:
                    _BODIES.pop(id(hit[1]), None)  # the old version's text goes with it
                hit = (stamp, email.message_from_bytes(p.read_bytes(), policy=email.policy.default))
                _PARSED[p] = hit
            out.append((p, hit[1]))
        except (OSError, ValueError, RecursionError):
            continue
    return out


def _sent(msg) -> datetime | None:
    try:
        d = parsedate_to_datetime(str(msg.get("Date", "")))
    except (TypeError, ValueError):
        return None
    if d is None:
        return None
    return d.replace(tzinfo=TZ) if d.tzinfo is None else d.astimezone(TZ)


_BODIES: dict[int, tuple[email.message.EmailMessage, str]] = {}  # id(message) -> (message, its text)


def _body(msg) -> str:
    """The mail's text; worked out once per parsed message (the checks ask for the same bodies again and again)."""
    hit = _BODIES.get(id(msg))
    if hit is not None and hit[0] is msg:
        return hit[1]
    text = _body_text(msg)
    _BODIES[id(msg)] = (msg, text)
    return text


def _body_text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    return re.sub(r"<[^>]+>", " ", text) if part.get_content_type() == "text/html" else text


def _owner() -> tuple[str, str]:
    """(name, email) of the sandbox owner from profile.yaml; ('', '') when there is none."""
    try:
        import yaml

        data = yaml.safe_load((SANDBOX / "profile.yaml").read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 - no profile: no name in the greeting, no owner address
        return "", ""
    return str(data.get("name") or ""), str(data.get("email") or "").lower()


def _mail_ref(path: Path) -> str:
    return f"mail/{path.name}"


def _days(n: int) -> str:
    return "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days" if n > 0 else f"{-n} days ago"


# ---------- checks (each returns findings; none writes anything) ----------
def _check_new_items(use_model: bool) -> list[dict]:
    """New inbox files and mail, sorted by intake (model, or keywords when the model is off or not reachable)."""
    intake = _skill("intake")
    if use_model:
        cards = intake.process_inbox()
    else:  # intake.process_inbox without the model call
        seen, cards = intake._load_seen(), []
        SANDBOX.mkdir(parents=True, exist_ok=True)
        with (SANDBOX / "feed.jsonl").open("a", encoding="utf-8") as feed_file:
            for item in intake.new_items():
                full = intake._resolve(item["path"])
                text, headers = intake._read_text(full)
                card = intake._card(item, intake._keyword_classify(text, headers, full.name))
                feed_file.write(json.dumps(card, ensure_ascii=False) + "\n")
                seen[item["path"]] = item["id"]
                cards.append(card)
        intake._save_seen(seen)
    out = []
    for card in cards:
        if card.get("type") in ("newsletter", "scam"):  # newsletters are noise; scams get their own check
            continue
        kind = card.get("type") or "other"
        body = card.get("summary") or f"{kind.title()} from {card.get('party') or card['source']}"
        when = card.get("deadline") or card.get("date") or ""
        out.append(_finding("new_item", f"new:{card['path']}:{card['id']}", card["title"], body, when, card["path"]))
    return out


def _deadline_dates(text: str) -> list[tuple[date, str]]:
    """(date, sentence) for each date in a sentence of `text` that reads like a deadline (due, by, until, ...)."""
    documents, health = _skill("documents"), _skill("health")
    flat = " ".join(text.split())
    found: dict[date, str] = {}
    for sentence in re.split(r"(?<=[.!?])\s+", flat):
        if not documents._DEADLINE_WORDS.search(sentence):
            continue
        for d in {d for _, d in documents._dates_in(sentence)} | set(health._dates_in(sentence)):
            found.setdefault(d, sentence[:200])
    return sorted(found.items())


def _texts(mails: MailSnapshot) -> list[tuple[str, str, str]]:
    """(source, title, text) for every text doc (docs/*.txt|md) and every mail that is not a newsletter."""
    out: list[tuple[str, str, str]] = []
    docs = SANDBOX / "docs"
    if docs.is_dir():
        for p in sorted(docs.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".txt", ".md"):
                text = p.read_text(encoding="utf-8", errors="replace")
                title = next((ln.strip("# ").strip() for ln in text.splitlines() if ln.strip()), p.stem)
                out.append((p.relative_to(SANDBOX).as_posix(), title, text))
    for p, msg in mails:
        if not msg.get("List-Unsubscribe"):
            out.append((_mail_ref(p), str(msg.get("Subject", p.stem)), f"{msg.get('Subject', '')}.\n{_body(msg)}"))
    return out


def _check_deadlines(today: date, mails: MailSnapshot) -> list[dict]:
    """Open tasks due within DEADLINE_DAYS (or overdue) and deadlines in text documents and personal mail."""
    out = []
    horizon = today + timedelta(days=DEADLINE_DAYS)
    for task in _skill("tasks")._load():
        if task["done"] or not task["due"]:
            continue
        try:
            due = date.fromisoformat(task["due"])
        except ValueError:
            continue
        if due <= horizon:
            late = due < today
            body = f"Task due {due.isoformat()} ({_days((due - today).days)})" + (", overdue" if late else "")
            key = f"deadline:task:{task['text']}:{task['due']}"
            out.append(
                _finding("deadline", key, task["text"], body, task["due"], "tasks", "high" if late else "normal")
            )
    for source, title, text in _texts(mails):
        for d, sentence in _deadline_dates(text):
            if today <= d <= horizon:
                left = (d - today).days
                body = f"Due {d.isoformat()} ({_days(left)}): {sentence}"
                key = f"deadline:{source}:{d.isoformat()}"
                out.append(
                    _finding("deadline", key, title, body, d.isoformat(), source, "high" if left <= 1 else "normal")
                )
    return out


def _paid_texts() -> str:
    """The text column of every outgoing payment in the bank statements (docs/*.csv with an amount column), upper
    case and joined: an invoice number found here has been paid."""
    import csv

    lines = []
    for p in sorted((SANDBOX / "docs").glob("*.csv")):
        try:
            rows = list(csv.DictReader(p.read_text(encoding="utf-8").splitlines()))
        except (OSError, UnicodeDecodeError, csv.Error):
            continue
        for row in rows:
            amount = next((v for k, v in row.items() if k and k.lower().startswith("amount")), None)
            if amount and amount.strip().startswith("-"):
                lines.append(" ".join(str(v) for v in row.values() if v))
    return "\n".join(lines).upper()


def _check_bills(today: date, mails: MailSnapshot) -> list[dict]:
    """Invoices in mail due within BILL_DAYS (or up to 30 days overdue), read with the money skill's parser. Skipped:
    the owner's own invoices, and invoices whose number shows up as paid in a bank statement. A reminder and its
    invoice are one bill: the latest mail per invoice number wins."""
    money = _skill("money")
    owner_name, owner_mail = _owner()
    paid = _paid_texts()
    latest: dict[str, tuple[datetime, Path, object, str]] = {}
    for p, msg in mails:
        text = money._text_of(p)
        if msg.get("List-Unsubscribe") or not _BILL_WORDS.search(text):
            continue
        if owner_mail and parseaddr(str(msg.get("From", "")))[1].lower() == owner_mail:
            continue
        m = _NUMBER.search(str(msg.get("Subject", ""))) or _NUMBER.search(text)
        number = m.group(0) if m else p.name
        if m and re.search(rf"\b{re.escape(number.upper())}\b", paid):
            continue
        sent = _sent(msg) or datetime.min.replace(tzinfo=TZ)
        if number not in latest or sent >= latest[number][0]:
            latest[number] = (sent, p, msg, text)
    out = []
    for _, p, msg, text in latest.values():
        info = money._parse(text)
        if owner_name and str(info.get("payee", "")).strip().lower() == owner_name.lower():
            continue
        try:
            due = date.fromisoformat(str(info.get("due", "")))
        except ValueError:
            continue
        left = (due - today).days
        if not -30 <= left <= BILL_DAYS:
            continue
        amount = f"{info.get('currency', '')} {info['amount']:.2f}".strip() if "amount" in info else "amount unknown"
        payee = info.get("payee") or str(msg.get("From", ""))
        body = f"{payee}: {amount}, due {due.isoformat()} ({_days(left)})"
        if "iban_invalid" in info:
            body += "; the IBAN fails its check, confirm it before paying"
        title = str(msg.get("Subject", p.stem))
        priority = "high" if left <= 2 or "iban_invalid" in info else "normal"
        out.append(
            _finding(
                "bill", f"bill:{_mail_ref(p)}:{due.isoformat()}", title, body, due.isoformat(), _mail_ref(p), priority
            )
        )
    return out


def _events():
    return sorted(_skill("calendar")._load(), key=lambda e: e.start)


def _hhmm(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%H:%M")


def _check_calendar(now: datetime, mails: MailSnapshot) -> list[dict]:
    """Overlapping events from today on, events tomorrow, and wrong-day bookings: an event or a booking mail whose
    weekday does not match its date (e.g. 'Thursday review' on a Wednesday, 'Mon 15 Dec' when the 15th is a Tuesday)."""
    today = now.date()
    events = [e for e in _events() if e.end.astimezone(TZ).date() >= today]
    out = []
    for i, a in enumerate(events):
        for b in events[i + 1 :]:
            if b.start >= a.end:
                break
            day = a.start.astimezone(TZ).date()
            body = (
                f"{a.summary} ({_hhmm(a.start)}-{_hhmm(a.end)}) overlaps {b.summary} "
                f"({_hhmm(b.start)}-{_hhmm(b.end)}) on {day.strftime('%a %d %b')}"
            )
            key = f"conflict:{a.uid}|{b.uid}:{a.start.isoformat()}|{b.start.isoformat()}"
            out.append(
                _finding(
                    "conflict",
                    key,
                    f"Calendar conflict: {a.summary} / {b.summary}",
                    body,
                    a.start.isoformat(),
                    "calendar",
                    "high",
                )
            )
    for e in events:
        start = e.start.astimezone(TZ)
        m = _WEEKDAY_WORD.search(e.summary)
        if m and _DAY_NAMES.index(m.group(1).lower()) != start.weekday():
            body = f"'{e.summary}' is booked on {start.strftime('%A %d %b')}, not on a {m.group(1).title()}"
            key = f"conflict:wrongday:{e.uid}:{start.isoformat()}"
            out.append(
                _finding("conflict", key, f"Wrong day? {e.summary}", body, start.isoformat(), "calendar", "high")
            )
        if start.date() == today + timedelta(days=1):
            where = f" at {e.location}" if e.location else ""
            body = f"Tomorrow {_hhmm(e.start)}-{_hhmm(e.end)}{where}"
            out.append(
                _finding("event", f"event:{e.uid}:{start.isoformat()}", e.summary, body, start.isoformat(), "calendar")
            )
    for p, msg in mails:
        if msg.get("List-Unsubscribe"):
            continue
        sent = _sent(msg)
        text = f"{msg.get('Subject', '')}\n{_body(msg)}"
        for m in _WEEKDAY_DATE.finditer(text):
            year = int(m.group(4)) if m.group(4) else (sent.year if sent else today.year)
            try:
                d = date(year, _MONTHS[m.group(3)[:3].lower()], int(m.group(2)))
            except ValueError:
                continue
            if not m.group(4) and sent and d < sent.date() - timedelta(days=180):
                d = d.replace(year=year + 1)
            if d < today or d.weekday() == [n[:3] for n in _DAY_NAMES].index(m.group(1)[:3].lower()):
                continue
            body = f"'{m.group(0)}' in this mail: {d.strftime('%d %b %Y')} is a {d.strftime('%A')}."
            body += " Check the day before you book."
            key = f"conflict:wrongday:{_mail_ref(p)}:{m.group(0).lower()}"
            out.append(
                _finding(
                    "conflict",
                    key,
                    f"Wrong day? {msg.get('Subject', p.stem)}",
                    body,
                    d.isoformat(),
                    _mail_ref(p),
                    "high",
                )
            )
    return out


def _check_quiet_threads(now: datetime, mails: MailSnapshot) -> list[dict]:
    """Threads whose last message is someone asking the owner something, unanswered (no reply, no draft) for more than
    QUIET_DAYS and at most QUIET_MAX_DAYS days."""
    owner_mail = _owner()[1]
    by_mid = {str(m.get("Message-ID", "")).strip(): p for p, m in mails if m.get("Message-ID")}
    parent: dict[Path, Path] = {}
    answered: set[str] = set()
    for p, m in mails:
        refs = str(m.get("In-Reply-To", "")).split() or str(m.get("References", "")).split()[-1:]
        if refs and refs[-1] in by_mid and by_mid[refs[-1]] != p:
            parent[p] = by_mid[refs[-1]]
    drafts = SANDBOX / "outbox" / "drafts"
    for d in sorted(drafts.glob("*.eml")) if drafts.is_dir() else []:
        try:
            dm = email.message_from_bytes(d.read_bytes(), policy=email.policy.default)
        except (OSError, ValueError):
            continue
        answered.update(str(dm.get("In-Reply-To", "")).split())
        answered.update(str(dm.get("References", "")).split())

    def root(p: Path) -> Path:
        seen = set()
        while p in parent and p not in seen:
            seen.add(p)
            p = parent[p]
        return p

    threads: dict[Path, list[tuple[datetime, Path, object]]] = {}
    for p, m in mails:
        sent = _sent(m)
        if sent is not None:
            threads.setdefault(root(p), []).append((sent, p, m))
    security = _skill("security")
    out = []
    for first, items in threads.items():
        items.sort(key=lambda it: it[0])
        sent, p, m = items[-1]
        addr = parseaddr(str(m.get("From", "")))[1].lower()
        mid = str(m.get("Message-ID", "")).strip()
        if not addr or addr == owner_mail or _AUTOMATED.match(addr) or m.get("List-Unsubscribe") or mid in answered:
            continue
        waited = (now - sent).days
        if not QUIET_DAYS < waited <= QUIET_MAX_DAYS:
            continue
        # The last message, or the one before it from the same sender (a follow-up like "calculation attached"),
        # must ask the owner something.
        asks = [x for _, x, mm in items if parseaddr(str(mm.get("From", "")))[1].lower() == addr]
        texts = [_body(mm) for _, x, mm in items[-2:] if x in asks]
        if not any(_ASKS.search(t) for t in texts):
            continue
        if security._analyse(p)[0] >= SCAM_SCORE:
            continue
        who = parseaddr(str(m.get("From", "")))[0] or addr
        subject = str(items[0][2].get("Subject", first.stem))
        body = f"{who} is waiting for your reply since {sent.strftime('%a %d %b')} ({waited} days)"
        key = f"quiet:{_mail_ref(first)}:{mid or p.name}"
        out.append(_finding("quiet_thread", key, f"Waiting on you: {subject}", body, sent.isoformat(), _mail_ref(p)))
    return out


def _check_home(today: date, mails: MailSnapshot) -> list[dict]:
    """Return windows and warranties that end within WINDOW_DAYS days. Return windows come from the home skill's order
    rows, plus any 'return ... until <date>' sentence in a source those rows don't cover (no delivery date found)."""
    home = _skill("home")
    out = []
    returns = [
        (f"mail/{r['source']}" if r["source"].endswith(".eml") else f"docs/{r['source']}", r["name"], r["last_day"], "")
        for r in home._order_rows()
    ]
    known = {src for src, *_ in returns}
    for source, title, text in _texts(mails):
        if source not in known:
            returns += [(source, title, d, s) for d, s in _deadline_dates(text) if _RETURN.search(s)]
    orders: set[str] = set()  # "shipped" and "delivered" mails of one order are one return window
    for source, title, last_day, sentence in returns:
        left = (last_day - today).days
        m = _NUMBER.search(title)
        if m and m.group(0) in orders:
            continue
        if 0 <= left <= WINDOW_DAYS:
            if m:
                orders.add(m.group(0))
            body = f"Return by {last_day.isoformat()} ({_days(left)})" + (f": {sentence}" if sentence else "")
            key = f"return:{source}:{last_day.isoformat()}"
            out.append(
                _finding("return", key, title, body, last_day.isoformat(), source, "high" if left <= 3 else "normal")
            )
    said: list[tuple[date, set[str]]] = []  # the registration and the reminder mail of one product: said once
    for r in home._warranty_rows():
        if not r["end"]:
            continue
        words = {w for w in re.findall(r"[a-z]{4,}", r["name"].lower()) if w not in ("your", "warranty", "ends")}
        if any(end == r["end"] and words & seen for end, seen in said):
            continue
        said.append((r["end"], words))
        left = (r["end"] - today).days
        if 0 <= left <= WINDOW_DAYS:
            body = f"{r['years']}-year warranty ends {r['end'].isoformat()} ({_days(left)})"
            key = f"warranty:{r['source']}:{r['end'].isoformat()}"
            out.append(
                _finding(
                    "warranty",
                    key,
                    r["name"],
                    body,
                    r["end"].isoformat(),
                    r["source"],
                    "high" if left <= 3 else "normal",
                )
            )
    return out


def _check_health(today: date) -> list[dict]:
    """Check-ups (dentist, eye test, car service, vaccination) whose next due date has passed."""
    out = []
    line = re.compile(r"^(?P<kind>.+?): last (?P<last>\S+) \((?P<src>.+?)\), next due (?P<due>\d{4}-\d{2}-\d{2})")
    for row in _skill("health").appointments_due().splitlines():
        m = line.match(row)
        if not m:
            continue
        due = date.fromisoformat(m["due"])
        if due < today:
            body = f"Last {m['kind']} visit {m['last']}, the next one was due {m['due']}: time to book it"
            key = f"checkup:{m['kind']}:{m['due']}"
            out.append(_finding("checkup", key, f"{m['kind'].capitalize()} overdue", body, m["due"], m["src"]))
    return out


def _check_scams(mails: MailSnapshot) -> list[dict]:
    """Mail the security skill scores as suspicious (score 3+) or phishing (6+)."""
    security = _skill("security")
    out = []
    for p, _ in mails:
        score, signals, subject = security._analyse(p)
        if score < SCAM_SCORE:
            continue
        verdict = security._verdict(score)
        why = signals[0] if signals else "see check_email"
        body = f"{verdict.capitalize()} (score {score}): {why}. Don't click or pay."
        out.append(
            _finding(
                "scam",
                f"scam:{_mail_ref(p)}",
                subject or p.stem,
                body,
                "",
                _mail_ref(p),
                "high" if score >= 6 else "normal",
            )
        )
    return out


def _collect(now: datetime, new_items: bool, use_model: bool) -> list[dict]:
    """Every check's findings. A failing check is logged and skipped: one broken skill never stops the heartbeat."""
    today = now.date()
    try:
        mails = _mails()
    except Exception as e:  # noqa: BLE001 - a mail scan failure must not stop the other checks
        _log.warning("homebase heartbeat: could not scan mail: %s", e)
        mails = []
    checks = [
        (_check_bills, (today, mails)),
        (_check_home, (today, mails)),
        (_check_calendar, (now, mails)),
        (_check_quiet_threads, (now, mails)),
        (_check_health, (today,)),
        (_check_scams, (mails,)),
        (_check_deadlines, (today, mails)),
    ]
    if new_items:
        checks.insert(0, (_check_new_items, (use_model,)))
    found: list[dict] = []
    for fn, args in checks:
        try:
            found += fn(*args)
        except Exception as e:  # noqa: BLE001
            _log.warning("homebase heartbeat: %s failed: %s", fn.__name__, e)
    # A deadline that another check already reports (the bill's due date, the return window) is said once.
    # new_item doesn't count: it is raised only on the first check, so the deadline would surface on the second.
    taken = {(f["source"], f["when"][:10]) for f in found if f["kind"] not in ("deadline", "new_item")}
    # A bill that is also an unanswered mail (a fine from an office) is a bill: paying it is the answer.
    billed = {f["source"] for f in found if f["kind"] == "bill"}
    unique, keys = [], set()
    deadlines: list[tuple[str, set[str]]] = []  # the school's mail and the scanned slip: one deadline
    for f in found:
        if f["kind"] == "deadline" and (f["source"], f["when"][:10]) in taken:
            continue
        if f["kind"] == "deadline":
            words = {w for w in re.findall(r"[a-z]{7,}", f["title"].lower()) if w[:3] not in _MONTHS}
            words -= set(_DAY_NAMES)
            if any(day == f["when"][:10] and words & seen for day, seen in deadlines):
                continue
            deadlines.append((f["when"][:10], words))
        if f["kind"] == "quiet_thread" and f["source"] in billed:
            continue
        if f["key"] not in keys:
            keys.add(f["key"])
            unique.append(f)
    return unique


# ---------- notifications ----------
def _store() -> Path:
    return SANDBOX / "notifications.jsonl"


def _read() -> list[dict]:
    path = _store()
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("id"):
            out.append(item)
    return out


def run_check(now: datetime | None = None, *, use_model: bool = True) -> list[dict]:
    """Run every check once and return only the notifications not raised before (deduplicated by their stable key),
    after appending them to sandbox/notifications.jsonl. High priority first, then by date.

    Each: {id, key, kind, title, body, when, source, created, acked: False, priority: 'high'|'normal'}.
    use_model=False sorts new mail with keywords only (no model call)."""
    now = _now(now)
    found = _collect(now, new_items=True, use_model=use_model)
    created = now.isoformat(timespec="seconds")
    with _LOCK:
        known = {n.get("key") for n in _read()}
        fresh = []
        for f in found:
            if f["key"] in known:
                continue
            known.add(f["key"])
            fresh.append({"id": _id(f["key"]), **f, "created": created, "acked": False})
        fresh.sort(key=lambda n: (n["priority"] != "high", n["when"] or "9999"))
        if fresh:
            SANDBOX.mkdir(parents=True, exist_ok=True)
            with _store().open("a", encoding="utf-8") as fh:
                fh.writelines(json.dumps(n, ensure_ascii=False) + "\n" for n in fresh)
    return fresh


def notifications(limit: int = 50, include_acked: bool = False) -> list[dict]:
    """Stored notifications, newest first; acknowledged ones only with include_acked."""
    with _LOCK:
        items = _read()
    if not include_acked:
        items = [n for n in items if not n.get("acked")]
    return items[::-1][: max(0, int(limit))]


def ack(id: str) -> dict:
    """Mark one notification as seen and return it. Raises KeyError for an unknown id (the API answers 404)."""
    with _LOCK:
        items = _read()
        hit = next((n for n in items if n["id"] == id), None)
        if hit is None:
            raise KeyError(f"no notification with id '{id}'")
        hit["acked"] = True
        text = "".join(json.dumps(n, ensure_ascii=False) + "\n" for n in items)
        _store().write_text(text, encoding="utf-8")
    return hit


# ---------- briefing ----------
def _item(f: dict) -> dict:
    text = f["title"] if not f["body"] else f"{f['title']}: {f['body']}"
    return {"text": text, "source": f["source"], "when": f["when"], "priority": f["priority"]}


def _template_summary(day: date, sections: list[dict]) -> str:
    def n(count: int, word: str) -> str:
        return f"{count} {word}{'' if count == 1 else 's'}"

    today, waiting, coming, watch = (len(s["items"]) + s.get("more", 0) for s in sections)
    first = sections[0]["items"][0]["text"] if today else ""
    text = f"{day.strftime('%A %d %B').replace(' 0', ' ')}: {n(today, 'event')}"
    text += f" (first: {first})" if first else ""
    text += f", {n(waiting, 'thing')} waiting on you, {n(coming, 'item')} coming up this week"
    text += f" and {n(watch, 'warning')}." if watch else " and nothing to watch out for."
    return text


def _model_summary(day: date, sections: list[dict]) -> str:
    from kit import llm
    from kit.prompts import render

    lines = []
    for s in sections:
        lines.append(f"{s['title']}:")
        lines += [f"- {it['text']}" + (" [high]" if it["priority"] == "high" else "") for it in s["items"]] or [
            "- none"
        ]
        if s.get("more"):
            lines.append(f"- and {s['more']} more")
    prompt = render(APP_DIR, "_briefing", date=day.strftime("%A %d %B %Y"), input="\n".join(lines))
    result = llm.chat(_cfg(), [{"role": "user", "content": prompt}], max_tokens=220, timeout=90)
    return result.text.strip()


def briefing(date: str | None = None, now: datetime | None = None, *, use_model: bool = True) -> dict:
    """The daily briefing for `date` (YYYY-MM-DD, default today): {date, greeting, summary, summary_by, sections}.
    sections: Today (events), Waiting on you (deadlines, bills, replies owed, overdue check-ups), Coming up (next 7
    days), Watch out (scams, conflicts); each item {text, source, when, priority}. Every section but Today shows at
    most BRIEF_MAX items, the most pressing first; its "more" counts the rest. The summary is written by the chat
    model (prompts/_briefing.md) when Lemonade answers, else a template sentence. Reads only, writes nothing."""
    clock = _now(now)
    day = datetime.strptime(date, "%Y-%m-%d").date() if date else clock.date()
    at = clock if day == clock.date() else datetime.combine(day, time(8, 0), TZ)
    found = _collect(at, new_items=False, use_model=False)
    events = _events()
    todays = [e for e in events if e.start.astimezone(TZ).date() == day]
    later = [e for e in events if day < e.start.astimezone(TZ).date() <= day + timedelta(days=COMING_DAYS)]

    def event_item(e, with_day: bool) -> dict:
        start = e.start.astimezone(TZ)
        label = start.strftime("%a %d %b %H:%M") if with_day else f"{_hhmm(e.start)}-{_hhmm(e.end)}"
        where = f" ({e.location})" if e.location else ""
        return {
            "text": f"{label} {e.summary}{where}",
            "source": "calendar",
            "when": start.isoformat(),
            "priority": "normal",
        }

    def by_when(items: list[dict]) -> list[dict]:
        return sorted(items, key=lambda it: (it["priority"] != "high", it["when"] or "9999"))

    # Dated things (deadlines, bills) before replies owed, before check-ups that can wait a week.
    rank = {"deadline": 0, "bill": 0, "quiet_thread": 1, "checkup": 2}
    owed = [f for f in found if f["kind"] in rank]
    owed.sort(key=lambda f: (f["priority"] != "high", rank[f["kind"]], f["when"]))
    waiting = [_item(f) for f in owed]
    coming = [event_item(e, True) for e in later]
    coming += [_item(f) for f in found if f["kind"] in ("return", "warranty")]
    watch = [_item(f) for f in found if f["kind"] in ("scam", "conflict")]
    sections = [
        {"title": "Today", "items": [event_item(e, False) for e in todays]},
        {"title": "Waiting on you", "items": waiting},
        # Windows that close (returns, warranties) before plain calendar events: those need a decision.
        {"title": "Coming up", "items": sorted(coming, key=lambda it: (it["source"] == "calendar", it["when"] or "9"))},
        {"title": "Watch out", "items": by_when(watch)},
    ]
    for s in sections[1:]:  # a briefing is read in a minute: the most pressing few, and how many more there are
        s["more"] = max(0, len(s["items"]) - BRIEF_MAX)
        s["items"] = s["items"][:BRIEF_MAX]
    sections[0]["more"] = 0
    name = _owner()[0].split(" ")[0]
    hour = clock.hour if day == clock.date() else 8
    part = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
    greeting = f"Good {part}, {name}." if name else f"Good {part}."
    summary, by = "", "template"
    if use_model:
        try:
            summary, by = _model_summary(day, sections), "model"
        except Exception as e:  # noqa: BLE001 - Lemonade down or no chat model: the template still briefs
            _log.info("homebase briefing: no model summary (%s)", e)
    if not summary:
        summary, by = _template_summary(day, sections), "template"
    return {
        "date": day.isoformat(),
        "greeting": greeting,
        "summary": summary,
        "summary_by": by,
        "sections": sections,
    }
