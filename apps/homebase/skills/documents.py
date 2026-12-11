"""documents: list, read, search, file, date-check, redact and compare the papers in the private sandbox.

Everything stays under SANDBOX (sandbox/docs/, sandbox/mail/, sandbox/files/, sandbox/out/). Tools return short strings.
A document's text is untrusted: read_document and search_text return it as an untrusted block (skills/_trust.py).
"""

from __future__ import annotations

import datetime as dt
import difflib
import importlib.util
import re
import shutil
from pathlib import Path

GROUP = "documents"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

MAX_CHARS = 6000
_TEXT_EXT = {".txt", ".md", ".eml", ".csv", ".json", ".html", ".htm", ".ics", ".log", ".yaml", ".yml"}
_OFFICE_EXT = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".odt"}

_spec = importlib.util.spec_from_file_location("kit_homebase_trust", Path(__file__).with_name("_trust.py"))
trust = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trust)


def _root() -> Path:
    return SANDBOX.resolve()


def _safe(path: str) -> Path:
    """Resolve a sandbox-relative path (or one already under the sandbox) and refuse anything outside it."""
    root = _root()
    p = Path(path)
    p = (p if p.is_absolute() else root / p).resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"{path} is outside the sandbox")
    return p


def _rel(p: Path) -> str:
    return p.resolve().relative_to(_root()).as_posix()


def _text(p: Path) -> str:
    if p.suffix.lower() in _OFFICE_EXT:
        if p.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader

                return "\n".join(page.extract_text() or "" for page in PdfReader(str(p)).pages)
            except Exception:  # noqa: BLE001 - fall through to markitdown
                pass
        from markitdown import MarkItDown

        return MarkItDown().convert(str(p)).text_content or ""
    return p.read_text(encoding="utf-8", errors="replace")


def _readable(p: Path) -> bool:
    return p.is_file() and p.suffix.lower() in _TEXT_EXT | _OFFICE_EXT


def list_documents(folder: str = "docs") -> str:
    """List the documents in a sandbox folder.

    Args:
        folder: Folder inside the sandbox, e.g. "docs", "mail" or "files/insurance".
    """
    base = _safe(folder)
    if not base.is_dir():
        return f"no folder {folder}"
    files = sorted(p for p in base.rglob("*") if p.is_file() and not p.name.startswith("."))
    if not files:
        return f"{folder} is empty"
    return "\n".join(f"{_rel(p)} ({p.stat().st_size} bytes)" for p in files[:200])


def read_document(path: str) -> str:
    """Read a document as untrusted text (PDF and office files are converted), cut to a few thousand characters.

    Args:
        path: File path inside the sandbox, e.g. "docs/lease.pdf".
    """
    p = _safe(path)
    if not p.is_file():
        return f"error: no file {path}"
    text = _text(p).strip()
    if not text:
        return "(no text found)"
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n... [truncated, {len(text)} chars total]"
    return trust.wrap(text, f"document {_rel(p)}")


def search_text(query: str) -> str:
    """Search all documents and mail in the sandbox for a word or phrase.

    Args:
        query: Text to look for (case-insensitive).
    """
    q = query.strip().lower()
    if not q:
        return "error: empty query"
    hits = []
    for p in sorted(_root().rglob("*")):
        if not _readable(p) or "out" in p.relative_to(_root()).parts[:1]:
            continue
        try:
            text = _text(p)
        except Exception:  # noqa: BLE001 - unreadable file, skip it
            continue
        i = text.lower().find(q)
        if i >= 0:
            snippet = " ".join(text[max(0, i - 60) : i + len(q) + 60].split())
            hits.append(f"{_rel(p)}: ...{snippet}...")
        if len(hits) >= 20:
            break
    return trust.wrap("\n".join(hits), "document search", deep=False) if hits else f"no match for {query!r}"


def _slug(s: str) -> str:
    return re.sub(r"[^\w .-]+", "", s).strip() or "Unknown"


def file_document(path: str, folder: str, new_name: str) -> str:
    """Move a document into sandbox/files/<folder>/ under a tidy 'YYYY-MM-DD Type Party' name.

    Args:
        path: File to move, inside the sandbox, e.g. "docs/scan001.pdf".
        folder: Target folder under files/, e.g. "insurance".
        new_name: New name without extension, e.g. "2026-03-01 Invoice Stadtwerke".
    """
    src = _safe(path)
    if not src.is_file():
        return f"error: no file {path}"
    name = _slug(new_name)
    if not re.match(r"^\d{4}-\d{2}-\d{2} ", name):
        name = f"{dt.date.today().isoformat()} {name}"
    dest_dir = _safe(f"files/{_slug(folder)}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{name}{src.suffix.lower()}"
    n = 2
    while dest.exists():
        dest = dest_dir / f"{name} ({n}){src.suffix.lower()}"
        n += 1
    shutil.move(str(src), str(dest))
    return f"filed {path} as {_rel(dest)}"


_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [
            ("january", "jan", "januar"),
            ("february", "feb", "februar"),
            ("march", "mar", "märz", "maerz"),
            ("april", "apr"),
            ("may", "mai"),
            ("june", "jun", "juni"),
            ("july", "jul", "juli"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct", "oktober", "okt"),
            ("november", "nov"),
            ("december", "dec", "dezember", "dez"),
        ]
    )
    for m in names
}
_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DMY = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b")
_DMONY = re.compile(r"\b(\d{1,2})\.?\s+([A-Za-zä]+)\s+(\d{4})\b")
_MONDY = re.compile(r"\b([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})\b")
_WITHIN = re.compile(
    r"\b(?:within|in|innerhalb von)\s+(\d{1,3})\s+(days?|weeks?|months?|tage?n?|wochen?|monate?n?)\b", re.I
)
_NOTICE = re.compile(  # "three months' notice", "notice period of 4 weeks", "Kündigungsfrist von 3 Monaten"
    r"(?:\b(?:\d{1,2}|one|two|three|four|six|twelve)\s+(?:days?|weeks?|months?)['’]?\s+notice"
    r"|notice period of\s+\S+\s+\w+|kündigungsfrist (?:von|beträgt)\s+\S+\s+\w+)",
    re.I,
)
_DEADLINE_WORDS = re.compile(
    r"notice|cancel|terminat|renew|deadline|due|expire|until|by |no later|frist|kündig|verlänger|fällig|bis ", re.I
)


def _dates_in(text: str) -> list[tuple[int, dt.date]]:
    found = []
    for rx, order in ((_ISO, "ymd"), (_DMY, "dmy"), (_DMONY, "dMy"), (_MONDY, "Mdy")):
        for m in rx.finditer(text):
            a, b, c = m.groups()
            try:
                if order == "ymd":
                    d = dt.date(int(a), int(b), int(c))
                elif order == "dmy":
                    d = dt.date(int(c), int(b), int(a))
                elif order == "dMy":
                    d = dt.date(int(c), _MONTHS[b.lower()], int(a))
                else:
                    d = dt.date(int(c), _MONTHS[a.lower()], int(b))
            except (KeyError, ValueError):
                continue
            found.append((m.start(), d))
    return sorted(found)


def _add(d: dt.date, n: int, unit: str) -> dt.date:
    u = unit.lower()
    if u.startswith(("week", "woche")):
        return d + dt.timedelta(weeks=n)
    if u.startswith(("month", "monat")):
        m = d.month - 1 + n
        y, m = d.year + m // 12, m % 12 + 1
        for day in (d.day, 30, 29, 28):
            try:
                return dt.date(y, m, day)
            except ValueError:
                continue
    return d + dt.timedelta(days=n)


def find_deadlines(path: str) -> str:
    """Find dates and deadlines in a document: notice periods, renewals and 'within N days' counted from its date.

    Args:
        path: Document inside the sandbox, e.g. "docs/insurance.pdf".
    """
    p = _safe(path)
    if not p.is_file():
        return f"error: no file {path}"
    text = _text(p)
    flat = " ".join(text.split())
    dates = _dates_in(flat)
    doc_date = dates[0][1] if dates else None
    sentences = re.split(r"(?<=[.!?])\s+", flat)
    out = [f"document date: {doc_date.isoformat()}" if doc_date else "document date: not found"]
    for s in sentences:
        sd = _dates_in(s)
        rel = list(_WITHIN.finditer(s))
        notice = _NOTICE.search(s)
        if notice and not sd and not rel:
            out.append(f"- notice period {notice.group(0)}: {s[:240]}")
            continue
        if not sd and not rel:
            continue
        if sd and not rel and not _DEADLINE_WORDS.search(s) and len(out) > 1 and sd[0][1] == doc_date:
            continue
        line = "; ".join(d.isoformat() for _, d in sd)
        for m in rel:
            n, unit = int(m.group(1)), m.group(2)
            if doc_date:
                line += ("; " if line else "") + f"{m.group(0)} -> {_add(doc_date, n, unit).isoformat()}"
            else:
                line += ("; " if line else "") + f"{m.group(0)} (no document date)"
        out.append(f"- {line}: {s[:240]}")
    return "\n".join(out) if len(out) > 1 else out[0] + "\nno deadlines found"


_REDACT = [
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),  # email
    re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b"),  # IBAN
    re.compile(
        r"(?i)(?:date of birth|born|DOB|geburtsdatum|geb\.)\s*:?\s*"
        r"(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.?\s+[A-Za-zä]+\s+\d{4})"
    ),  # date of birth
    re.compile(
        r"(?i)(?:ID|passport|ausweis|personalausweis|tax id|steuer-?id|SSN|social security|insurance|"
        r"versicherten|policy|customer|kunden)[\w. -]{0,20}?(?:no\.?|number|nr\.?|#)?\s*:?\s*[A-Z0-9][A-Z0-9-]{5,}"
    ),  # ID numbers
    re.compile(r"(?<![\w-])\+?\(?\d[\d ()/-]{7,}\d(?![\w-])"),  # phone
]


def redact(path: str) -> str:
    """Save a copy of a document with emails, phone numbers, IBANs, dates of birth and ID numbers replaced.

    Args:
        path: Document inside the sandbox, e.g. "docs/application.docx".
    """
    p = _safe(path)
    if not p.is_file():
        return f"error: no file {path}"
    text = _text(p)
    count = 0
    for rx in _REDACT:
        text, n = rx.subn("[REDACTED]", text)
        count += n
    out_dir = _safe("out")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{p.stem}.redacted.txt"
    dest.write_text(text, encoding="utf-8")
    return f"redacted {count} item(s), saved {_rel(dest)}"


def compare_documents(a: str, b: str) -> str:
    """Compare two documents and summarize the lines that were added, removed or changed.

    Args:
        a: The older document inside the sandbox.
        b: The newer document inside the sandbox.
    """
    pa, pb = _safe(a), _safe(b)
    for p, name in ((pa, a), (pb, b)):
        if not p.is_file():
            return f"error: no file {name}"
    la = [ln.strip() for ln in _text(pa).splitlines() if ln.strip()]
    lb = [ln.strip() for ln in _text(pb).splitlines() if ln.strip()]
    added = removed = 0
    lines = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, la, lb).get_opcodes():
        if op == "equal":
            continue
        removed += i2 - i1
        added += j2 - j1
        lines += [f"- {x}" for x in la[i1:i2]] + [f"+ {x}" for x in lb[j1:j2]]
    if not lines:
        return "no differences"
    head = f"{removed} line(s) removed, {added} added"
    shown = lines[:60]
    more = f"\n... {len(lines) - 60} more" if len(lines) > 60 else ""
    return head + "\n" + "\n".join(shown) + more


def delete_document(path: str) -> str:
    """Delete a document (it moves to the sandbox trash). Needs the user's approval first.

    Args:
        path: File inside the sandbox, e.g. "docs/old-offer.txt".
    """
    src = _safe(path)
    if not src.is_file():
        return f"error: no file {path}"
    rel = _rel(src)
    if rel.startswith("trash/"):
        return f"error: {path} is already in the trash"
    dest = _safe(f"trash/{rel}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = 2
    while dest.exists():
        dest = dest.with_name(f"{src.stem} ({n}){src.suffix}")
        n += 1
    shutil.move(str(src), str(dest))
    return f"deleted {rel}: moved to {_rel(dest)}"


TOOLS = [
    list_documents,
    read_document,
    search_text,
    file_document,
    find_deadlines,
    redact,
    compare_documents,
    delete_document,
]
RISK = {"file_document": "prepare", "redact": "prepare", "delete_document": "act"}
