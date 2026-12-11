"""people: the address book of the Homebase inbox (vCard 3.0/4.0, stdlib only).

Contacts live in sandbox/contacts.vcf. Tools return short strings; bad input raises ValueError,
which the agent loop sends back to the model as "error: ...".
"""

from __future__ import annotations

import datetime as _dt
import re
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import Path

GROUP = "people"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

# contact field -> vCard property
FIELDS = {
    "name": "FN",
    "email": "EMAIL",
    "phone": "TEL",
    "address": "ADR",
    "org": "ORG",
    "title": "TITLE",
    "website": "URL",
    "birthday": "BDAY",
    "note": "NOTE",
}
PROPS = {v: k for k, v in FIELDS.items()}
ALIASES = {"company": "org", "url": "website", "bday": "birthday", "tel": "phone", "mail": "email"}


# ---- vCard reader/writer -------------------------------------------------------------------------


def _unescape(v: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", r"\;")


def parse_vcards(text: str) -> list[dict]:
    """Parse vCard 3.0/4.0 text into a list of contact dicts (fields from FIELDS)."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw.strip():
            lines.append(raw)
    cards, cur = [], None
    for line in lines:
        if ":" not in line:
            continue
        head, value = line.split(":", 1)
        prop = head.split(";")[0].split(".")[-1].upper()
        if prop == "BEGIN":
            cur = {}
        elif prop == "END" and cur is not None:
            if not cur.get("name") and cur.get("_n"):
                parts = [p for p in cur["_n"].split(";") if p]
                cur["name"] = " ".join(reversed(parts[:2]))
            cur.pop("_n", None)
            if cur.get("name"):
                cards.append(cur)
            cur = None
        elif cur is not None:
            if prop == "N":
                cur["_n"] = value
            elif prop == "ADR":
                parts = [_unescape(p).strip() for p in re.split(r"(?<!\\);", value)]
                cur.setdefault("address", ", ".join(p for p in parts if p))
            elif prop in PROPS:
                cur.setdefault(PROPS[prop], _unescape(value).strip())
    return cards


def to_vcard(c: dict) -> str:
    """Render one contact dict as a vCard 3.0 block (CRLF line endings)."""
    name = c["name"]
    parts = name.split()
    n = f"{_escape(parts[-1])};{_escape(' '.join(parts[:-1]))};;;" if len(parts) > 1 else f"{_escape(name)};;;;"
    out = ["BEGIN:VCARD", "VERSION:3.0", f"FN:{_escape(name)}", f"N:{n}"]
    for field, prop in FIELDS.items():
        v = c.get(field)
        if field == "name" or not v:
            continue
        if field == "address":
            out.append(f"ADR;TYPE=WORK:;;{_escape(v)};;;;")
        elif field in ("website", "birthday"):
            out.append(f"{prop}:{v}")
        else:
            out.append(f"{prop}:{_escape(v)}")
    out.append("END:VCARD")
    return "\r\n".join(out) + "\r\n"


def _book() -> Path:
    return SANDBOX / "contacts.vcf"


def _load() -> list[dict]:
    p = _book()
    return parse_vcards(p.read_text(encoding="utf-8")) if p.exists() else []


def _save(cards: list[dict]) -> None:
    p = _book()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(to_vcard(c) for c in cards), encoding="utf-8", newline="")


def _find(cards: list[dict], name: str) -> dict | None:
    key = name.strip().lower()
    exact = [c for c in cards if c["name"].lower() == key]
    if exact:
        return exact[0]
    loose = [c for c in cards if key and key in c["name"].lower()]
    return loose[0] if len(loose) == 1 else None


def _summary(c: dict) -> str:
    bits = [c["name"]]
    for f in ("title", "org", "email", "phone", "address", "website", "birthday"):
        if c.get(f):
            bits.append(f"{f}: {c[f]}")
    return " | ".join(bits)


# ---- signature parsing ---------------------------------------------------------------------------

PHONE_RE = re.compile(r"(?:\+|00)?\d[\d ()./-]{6,}\d")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>]+|\b[\w-]+\.(?:com|org|net|io|de|eu|ai|co|dev)(?:/\S*)?\b", re.I)
CLOSINGS = re.compile(
    r"^(best|kind|warm)?\s*(regards|wishes)|^(cheers|thanks|thank you|best|sincerely|viele grüße|"
    r"mit freundlichen grüßen|liebe grüße|beste grüße)\b",
    re.I,
)
ADDRESS_RE = re.compile(r"\d.*,|\b\d{4,5}\b\s+\w+|\b(street|st\.|road|rd\.|avenue|ave|str\.|straße|strasse)\b", re.I)
TITLE_SPLIT = re.compile(r"\s*(?:,|\||\bat\b|@|–|—| - )\s*")


def _signature_lines(body: str) -> list[str]:
    lines = [ln.rstrip() for ln in body.replace("\r\n", "\n").split("\n")]
    lines = [ln for ln in lines if not ln.startswith(">")]
    for i in range(len(lines) - 1, -1, -1):
        if lines[i] in ("-- ", "--"):
            return [ln.strip() for ln in lines[i + 1 :] if ln.strip()]
    for i in range(len(lines) - 1, -1, -1):
        if CLOSINGS.match(lines[i].strip()) and len(lines[i].strip()) < 40:
            return [ln.strip() for ln in lines[i + 1 :] if ln.strip()]
    block: list[str] = []
    for ln in reversed(lines):
        if not ln.strip():
            if block:
                break
            continue
        block.insert(0, ln.strip())
    return block


def parse_signature(body: str, sender_name: str = "", sender_email: str = "") -> dict:
    """Pull name, title, company, phone, address, website out of an email's signature block."""
    c: dict = {}
    rest: list[str] = []
    for ln in _signature_lines(body)[:10]:
        low = ln.lower()
        label, _, val = ln.partition(":")
        val = val.strip() if _ and len(label) < 15 else ln
        if EMAIL_RE.search(ln) and not URL_RE.match(val):
            c.setdefault("email", EMAIL_RE.search(ln).group(0))
        elif re.match(r"(tel|phone|mobile|mob|cell|fon|t|m)\b", low) and PHONE_RE.search(ln):
            c.setdefault("phone", PHONE_RE.search(ln).group(0).strip())
        elif URL_RE.search(ln) and len(ln.split()) <= 3:
            c.setdefault("website", URL_RE.search(ln).group(0).rstrip(".,"))
        elif PHONE_RE.fullmatch(val):
            c.setdefault("phone", val)
        elif ADDRESS_RE.search(ln) and not c.get("address"):
            c["address"] = val
        else:
            rest.append(ln)
    if rest and (not sender_name or rest[0].lower() == sender_name.lower() or len(rest[0].split()) in (2, 3)):
        if not TITLE_SPLIT.search(rest[0]) or rest[0].lower() == sender_name.lower():
            c["name"] = rest.pop(0)
    c.setdefault("name", sender_name)
    if rest:
        parts = [p for p in TITLE_SPLIT.split(rest[0], maxsplit=1) if p]
        if len(parts) == 2:
            c["title"], c["org"] = parts
            rest.pop(0)
        else:
            c["title"] = rest.pop(0)
            if rest:
                c["org"] = rest.pop(0)
    if sender_email:
        c.setdefault("email", sender_email)
    return {k: v for k, v in c.items() if v}


# ---- tools ---------------------------------------------------------------------------------------


def find_contact(query: str) -> str:
    """Search the address book by name, email, phone, company or title.

    Args:
        query: text to look for, e.g. 'Anna' or 'acme.com'
    """
    q = query.strip().lower()
    if not q:
        raise ValueError("query is empty; give part of a name, email, phone or company")
    hits = [c for c in _load() if any(q in str(v).lower() for v in c.values())]
    if not hits:
        return f"no contact matches '{query}'"
    return "\n".join(_summary(c) for c in hits[:10])


def add_contact(name: str, email: str = "", phone: str = "", address: str = "", org: str = "") -> str:
    """Add a person to the address book (or fill in missing fields if they already exist).

    Args:
        name: full name, e.g. 'Anna Weber'
        email: email address
        phone: phone number
        address: postal address on one line
        org: company or organisation
    """
    if not name.strip():
        raise ValueError("name is required")
    if email and not EMAIL_RE.fullmatch(email.strip()):
        raise ValueError(f"'{email}' does not look like an email address")
    return _merge({"name": name.strip(), "email": email, "phone": phone, "address": address, "org": org})


def _merge(new: dict) -> str:
    cards = _load()
    new = {k: v.strip() for k, v in new.items() if v and v.strip()}
    old = _find(cards, new["name"])
    if old is None and new.get("email"):
        old = next((c for c in cards if c.get("email", "").lower() == new["email"].lower()), None)
    if old is None:
        cards.append(new)
        _save(cards)
        return f"added {new['name']}"
    added = [k for k, v in new.items() if not old.get(k)]
    for k in added:
        old[k] = new[k]
    _save(cards)
    if not added:
        return f"{old['name']} already up to date"
    return f"{old['name']} already known; filled in {', '.join(added)}"


def update_contact(name: str, field: str, value: str) -> str:
    """Change one field of an existing contact.

    Args:
        name: the contact's name (or a unique part of it)
        field: one of name, email, phone, address, org, title, website, birthday, note
        value: the new value (empty clears the field); birthday as YYYY-MM-DD
    """
    f = ALIASES.get(field.strip().lower(), field.strip().lower())
    if f not in FIELDS:
        raise ValueError(f"unknown field '{field}'; use one of {', '.join(FIELDS)}")
    if f == "name" and not value.strip():
        raise ValueError("a contact needs a name")
    if f == "birthday" and value and _bday(value) is None:
        raise ValueError(f"birthday '{value}' is not a date like 1990-04-23")
    cards = _load()
    c = _find(cards, name)
    if c is None:
        raise ValueError(f"no single contact named '{name}'; try find_contact first")
    c[f] = value.strip()
    if not c[f]:
        del c[f]
    _save(cards)
    return f"updated {c['name']}: {f} = {value.strip() or '(cleared)'}"


def contact_from_email(email_id: str) -> str:
    """Read the signature of an email in the inbox and add or update the sender as a contact.

    Args:
        email_id: the email's id, i.e. the file name in mail/ without '.eml'
    """
    eid = email_id.strip().removesuffix(".eml")
    if not re.fullmatch(r"[\w.-]+", eid) or eid.startswith("."):
        raise ValueError(f"'{email_id}' is not a valid email id")
    path = SANDBOX / "mail" / f"{eid}.eml"
    if not path.exists():
        raise ValueError(f"no email with id '{eid}'")
    msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    sender_name, sender_email = parseaddr(str(msg.get("From", "")))
    part = msg.get_body(preferencelist=("plain",))
    body = part.get_content() if part else ""
    c = parse_signature(body, sender_name, sender_email)
    if not c.get("name"):
        raise ValueError("could not find a name in that email")
    return _merge(c) + f" ({_summary(c)})"


def export_contact(name: str) -> str:
    """Write one contact to its own .vcf file in out/ (to share or import on a phone).

    Args:
        name: the contact's name (or a unique part of it)
    """
    c = _find(_load(), name)
    if c is None:
        raise ValueError(f"no single contact named '{name}'; try find_contact first")
    out = SANDBOX / "out"
    out.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", c["name"].lower()).strip("-") or "contact"
    path = out / f"{slug}.vcf"
    path.write_text(to_vcard(c), encoding="utf-8", newline="")
    return f"saved out/{path.name}"


def _bday(v: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"(?:\d{4}|--)-?(\d{2})-?(\d{2})(?:T.*)?", v.strip())
    if not m:
        return None
    month, day = int(m.group(1)), int(m.group(2))
    try:
        _dt.date(2000, month, day)
    except ValueError:
        return None
    return month, day


def _today() -> _dt.date:
    return _dt.date.today()


def birthdays_coming(days: int = 30) -> str:
    """List contacts whose birthday falls within the next few days (today included).

    Args:
        days: how many days ahead to look
    """
    if days < 0 or days > 366:
        raise ValueError("days must be between 0 and 366")
    today = _today()
    found = []
    for c in _load():
        md = _bday(c.get("birthday", ""))
        if not md:
            continue
        month, day = md
        for year in (today.year, today.year + 1):
            try:
                d = _dt.date(year, month, day)
            except ValueError:  # 29 Feb in a non-leap year
                d = _dt.date(year, 3, 1)
            if 0 <= (d - today).days <= days:
                found.append(((d - today).days, d, c["name"]))
                break
    if not found:
        return f"no birthdays in the next {days} days"
    found.sort()
    return "\n".join(f"{d.isoformat()} {name}" + (" (today)" if n == 0 else f" (in {n} days)") for n, d, name in found)


TOOLS = [find_contact, add_contact, update_contact, contact_from_email, export_contact, birthdays_coming]
RISK = {
    "add_contact": "prepare",
    "update_contact": "prepare",
    "contact_from_email": "prepare",
    "export_contact": "prepare",
}
