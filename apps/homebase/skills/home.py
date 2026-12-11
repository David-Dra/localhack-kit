"""homebase skill "home": things you own, returns, contracts and meter readings.

Reads sandbox/mail/*.eml and sandbox/docs/* (stdlib only), keeps a register in sandbox/home.json
and writes drafts to sandbox/outbox/drafts. Every tool returns a short string for the model.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path

GROUP = "home"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

_ISO = r"(\d{4})-(\d{2})-(\d{2})"
_DE = r"(\d{1,2})\.(\d{1,2})\.(\d{4})"
_DATE = re.compile(rf"{_ISO}|{_DE}")
_WARRANTY = re.compile(r"(\d+)[\s-]*(?:years?|jahre?n?)[\s-]*(?:warranty|garantie|gewährleistung)", re.I)
_WARRANTY_ALT = re.compile(r"(?:warranty|garantie)[^\d\n]{0,20}(\d+)\s*(?:years?|jahre?n?)", re.I)
_RETURN_DAYS = re.compile(r"(\d+)[\s-]*(?:days?|tage?n?)[\s-]*(?:return|rückgabe|widerruf)", re.I)
_NOTICE = re.compile(
    r"(?:notice(?: period)?|kündigungsfrist)[^\d\n]{0,20}(\d+)\s*(months?|monate?n?|weeks?|wochen)", re.I
)
_CONTRACT_KINDS = {
    "insurance": ("insurance", "versicherung"),
    "phone": ("phone", "mobile", "handy", "mobilfunk"),
    "gym": ("gym", "fitness"),
    "rent": ("rent", "lease", "miete"),
}


_MONTHS = {
    name: i + 1
    for i, names in enumerate(
        [
            ("january", "januar", "jan"),
            ("february", "februar", "feb"),
            ("march", "märz", "maerz", "mar"),
            ("april", "apr"),
            ("may", "mai"),
            ("june", "juni", "jun"),
            ("july", "juli", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("october", "oktober", "oct", "okt"),
            ("november", "nov"),
            ("december", "dezember", "dec", "dez"),
        ]
    )
    for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
# "3 December 2026", "3. Dezember 2026", "December 3, 2026"
_WORD_DATE = re.compile(
    rf"\b(\d{{1,2}})\.?\s+({_MONTH})\.?\s+(\d{{4}})|\b({_MONTH})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})", re.I
)


def _parse_date(text: str) -> date | None:
    """The first date in text: 2026-12-03, 03.12.2026, 3 December 2026 or December 3, 2026."""
    found = [m for m in (_DATE.search(text), _WORD_DATE.search(text)) if m]
    if not found:
        return None
    m = min(found, key=lambda m: m.start())
    try:
        if m.re is _WORD_DATE:
            if m.group(1):
                return date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
            return date(int(m.group(6)), _MONTHS[m.group(4).lower()], int(m.group(5)))
        if m.group(1):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return date(int(m.group(6)), int(m.group(5)), int(m.group(4)))
    except ValueError:
        return None


def _date_after(text: str, words: tuple[str, ...]) -> date | None:
    """The first date that follows one of words (on the same line), else None."""
    for line in text.splitlines():
        low = line.lower()
        for w in words:
            i = low.find(w)
            if i >= 0 and (d := _parse_date(line[i:])):
                return d
    return None


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    day = min(d.day, [31, 29 if (d.year + y) % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m])
    return date(d.year + y, m + 1, day)


def _sources() -> list[tuple[str, str, str]]:
    """(file name, title, text) for every mail and doc in the sandbox."""
    out = []
    for path in sorted((SANDBOX / "mail").glob("*.eml")):
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        out.append((path.name, str(msg.get("Subject", path.stem)), f"{msg.get('Subject', '')}\n{text}"))
    docs = SANDBOX / "docs"
    if docs.is_dir():
        for path in sorted(p for p in docs.rglob("*") if p.suffix.lower() in {".txt", ".md", ".eml"}):
            text = path.read_text(encoding="utf-8", errors="replace")
            title = next((ln.strip("# ").strip() for ln in text.splitlines() if ln.strip()), path.stem)
            out.append((path.name, title, text))
    return out


def _register() -> dict:
    path = SANDBOX / "home.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"items": [], "readings": []}


def _save_register(data: dict) -> None:
    SANDBOX.mkdir(parents=True, exist_ok=True)
    (SANDBOX / "home.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "draft"


def _write_draft(to: str, subject: str, body: str, stem: str) -> Path:
    folder = SANDBOX / "outbox" / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg["X-Homebase-Draft"] = "yes"
    msg.set_content(body)
    path = folder / f"{stem}.eml"
    path.write_bytes(bytes(msg))
    return path


def _sender(name: str) -> str:
    path = SANDBOX / "mail" / name
    if path.suffix == ".eml" and path.exists():
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        return str(msg.get("From", ""))
    return ""


def _find(query: str, rows: list[dict]) -> dict:
    q = query.lower().strip()
    hits = [r for r in rows if q and (q in r["name"].lower() or q in r["source"].lower())]
    if not hits:
        names = ", ".join(r["name"] for r in rows) or "none found"
        raise ValueError(f"no match for '{query}'; known: {names}")
    return hits[0]


def _warranty_rows() -> list[dict]:
    rows = []
    for name, title, text in _sources():
        m = _WARRANTY.search(text) or _WARRANTY_ALT.search(text)
        if not m:
            continue
        bought = _date_after(text, ("purchase", "bought", "kauf", "order date", "bestell", "date")) or _parse_date(text)
        years = int(m.group(1))
        end = _add_months(bought, 12 * years) if bought else None
        rows.append({"name": title, "source": name, "bought": bought, "years": years, "end": end})
    return rows


def _order_rows() -> list[dict]:
    rows = []
    for name, title, text in _sources():
        delivered = _date_after(text, ("delivered", "delivery", "geliefert", "zugestellt", "lieferung"))
        if not delivered:
            continue
        m = _RETURN_DAYS.search(text)
        days = int(m.group(1)) if m else (30 if "30" in text and "return" in text.lower() else 14)
        rows.append(
            {
                "name": title,
                "source": name,
                "delivered": delivered,
                "days": days,
                "last_day": delivered + timedelta(days=days),
            }
        )
    return rows


def _contract_rows() -> list[dict]:
    rows = []
    for name, title, text in _sources():
        low = text.lower()
        kind = next((k for k, words in _CONTRACT_KINDS.items() if any(w in low for w in words)), None)
        renewal = _date_after(text, ("renew", "verlänger", "ends", "endet", "term end", "laufzeit"))
        if not kind or not renewal:
            continue
        m = _NOTICE.search(text)
        if m:
            n, unit = int(m.group(1)), m.group(2).lower()
            last = renewal - timedelta(weeks=n) if unit.startswith(("week", "woche")) else _add_months(renewal, -n)
            notice = f"{n} {unit}"
        else:
            last, notice = _add_months(renewal, -1), "1 month (assumed)"
        rows.append(
            {"name": title, "source": name, "kind": kind, "renewal": renewal, "notice": notice, "last_day": last}
        )
    return rows


def warranties() -> str:
    """List products with their purchase date and warranty end, found in mail and docs.

    Also stores them in the home register (sandbox/home.json).
    """
    rows = _warranty_rows()
    if not rows:
        return "no warranties found in mail or docs"
    today = date.today()
    reg = _register()
    known = {i["name"] for i in reg["items"]}
    lines = []
    for r in rows:
        end = r["end"].isoformat() if r["end"] else "unknown"
        state = "" if not r["end"] else (" (expired)" if r["end"] < today else " (active)")
        lines.append(
            f"- {r['name']}: bought {r['bought'] or 'unknown'}, "
            f"{r['years']}y warranty until {end}{state} [{r['source']}]"
        )
        if r["name"] not in known:
            reg["items"].append(
                {"name": r["name"], "bought": str(r["bought"] or ""), "warranty_end": end, "source": r["source"]}
            )
    _save_register(reg)
    return "\n".join(lines)


def return_windows() -> str:
    """List orders with the delivery date and the last day to return them (14 or 30 days after delivery)."""
    rows = _order_rows()
    if not rows:
        return "no delivered orders found"
    today = date.today()
    out = []
    for r in rows:
        left = (r["last_day"] - today).days
        state = "closed" if left < 0 else f"{left} days left"
        out.append(
            f"- {r['name']}: delivered {r['delivered']}, return by {r['last_day']} "
            f"({r['days']} days, {state}) [{r['source']}]"
        )
    return "\n".join(out)


def draft_return_request(order: str) -> str:
    """Write a return request for an order as an email draft in outbox/drafts (it is not sent).

    Args:
        order: part of the order's subject or file name, as listed by return_windows
    """
    r = _find(order, _order_rows())
    body = (
        "Hello,\n\n"
        f'I would like to return my order "{r["name"]}", delivered on {r["delivered"]}.\n'
        f"I am within the {r['days']}-day return period (until {r['last_day']}).\n"
        "Please send me a return label and confirm the refund to my original payment method.\n\n"
        "Kind regards\n"
    )
    path = _write_draft(_sender(r["source"]), f"Return request: {r['name']}", body, f"return-{_slug(r['name'])}")
    return f"draft written: {path.relative_to(SANDBOX).as_posix()} (return by {r['last_day']})"


def contract_renewals() -> str:
    """List contracts (insurance, phone, gym, rent) with renewal date, notice period and the last day to cancel."""
    rows = _contract_rows()
    if not rows:
        return "no contracts found"
    today = date.today()
    out = []
    for r in sorted(rows, key=lambda r: r["last_day"]):
        left = (r["last_day"] - today).days
        state = "too late for this term" if left < 0 else f"{left} days left"
        out.append(
            f"- {r['name']} ({r['kind']}): renews {r['renewal']}, notice {r['notice']}, "
            f"cancel by {r['last_day']} ({state}) [{r['source']}]"
        )
    return "\n".join(out)


def draft_cancellation(contract: str) -> str:
    """Write a formal cancellation letter (.md) and an email draft (.eml) for a contract; nothing is sent.

    Args:
        contract: part of the contract's subject or file name, or its kind (insurance, phone, gym, rent)
    """
    rows = _contract_rows()
    q = contract.lower().strip()
    r = next((c for c in rows if c["kind"] == q), None) or _find(contract, rows)
    today = date.today()
    letter = (
        f"# Cancellation: {r['name']}\n\n"
        f"Date: {today.isoformat()}\n\n"
        "Dear Sir or Madam,\n\n"
        f'I hereby cancel my {r["kind"]} contract "{r["name"]}" at the next possible date, '
        f"which is {r['renewal']} by my records (notice period {r['notice']}).\n\n"
        "Please confirm the cancellation and the end date in writing.\n\n"
        "Kind regards\n"
    )
    stem = f"cancel-{_slug(r['name'])}"
    folder = SANDBOX / "outbox" / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    md = folder / f"{stem}.md"
    md.write_text(letter, encoding="utf-8")
    eml = _write_draft(_sender(r["source"]), f"Cancellation: {r['name']}", letter, stem)
    late = " WARNING: the last day to cancel has passed" if r["last_day"] < today else ""
    return (
        f"letter: {md.relative_to(SANDBOX).as_posix()}, draft: {eml.relative_to(SANDBOX).as_posix()}"
        f" (cancel by {r['last_day']}){late}"
    )


def meter_reading(kind: str, value: float, date: str = "") -> str:
    """Log a meter reading and report the consumption since the last reading of the same meter.

    Args:
        kind: the meter, e.g. electricity, gas, water
        value: the number shown on the meter
        date: reading date as YYYY-MM-DD; empty means today
    """
    from datetime import date as _date

    kind = kind.strip().lower()
    if not kind:
        raise ValueError("kind is required, e.g. 'electricity'")
    try:
        day = _date.fromisoformat(date) if date else _date.today()
    except ValueError as e:
        raise ValueError(f"date must be YYYY-MM-DD, got '{date}'") from e
    reg = _register()
    readings = reg.setdefault("readings", [])
    prev = [r for r in readings if r["kind"] == kind and r["date"] <= day.isoformat()]
    readings.append({"kind": kind, "value": float(value), "date": day.isoformat()})
    _save_register(reg)
    if not prev:
        return f"logged {kind} {value} on {day}; first reading, no consumption yet"
    last = max(prev, key=lambda r: r["date"])
    used = float(value) - last["value"]
    days = (day - _date.fromisoformat(last["date"])).days
    per_day = f", {used / days:.2f}/day" if days > 0 else ""
    return f"logged {kind} {value} on {day}; {used:g} used since {last['date']} ({days} days{per_day})"


TOOLS = [warranties, return_windows, draft_return_request, contract_renewals, draft_cancellation, meter_reading]
RISK = {
    "warranties": "prepare",  # also stores them in home.json
    "draft_return_request": "prepare",
    "draft_cancellation": "prepare",
    "meter_reading": "prepare",
}
