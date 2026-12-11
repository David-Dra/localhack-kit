"""Security skill: phishing checks on the inbox, link checks and prompt-injection checks. Offline, never opens links.

Mail lives in sandbox/mail/*.eml; quarantined mail moves to sandbox/mail/quarantine/.
"""

from __future__ import annotations

import email
import email.policy
import ipaddress
import re
import shutil
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

GROUP = "security"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

BRANDS = ["paypal", "apple", "microsoft", "google", "amazon", "netflix", "bank", "dhl", "fedex", "outlook", "office365"]
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly", "cutt.ly", "t.ly"}
RISKY_EXT = {
    ".exe",
    ".scr",
    ".js",
    ".vbs",
    ".bat",
    ".cmd",
    ".ps1",
    ".jar",
    ".iso",
    ".img",
    ".hta",
    ".lnk",
    ".docm",
    ".xlsm",
    ".msi",
    ".zip",
    ".rar",
    ".7z",
    ".html",
    ".htm",
}
URGENT = re.compile(
    r"\b(urgent|immediately|within 24 hours|account (will be )?(suspended|locked|closed)|verify your (account|identity)"
    r"|confirm your (password|details)|wire transfer|gift cards?|bitcoin|payment overdue|invoice attached"
    r"|reset your password|login credentials|unusual (sign-in|activity))\b",
    re.I,
)
SUSPICIOUS_TLDS = {"zip", "mov", "xyz", "top", "click", "country", "gq", "tk", "ml", "cf", "work", "support"}


def _mail_dir() -> Path:
    return SANDBOX / "mail"


def _find(id: str) -> Path | None:
    name = Path(id).name
    if not name.endswith(".eml"):
        name += ".eml"
    for base in (_mail_dir(), _mail_dir() / "quarantine"):
        p = base / name
        if p.is_file():
            return p
    return None


def _domain(addr: str) -> str:
    return parseaddr(addr or "")[1].rpartition("@")[2].lower().strip(">")


def _base(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host.lower()


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _host_signals(host: str) -> list[str]:
    out = []
    host = host.lower().strip(".")
    if not host:
        return out
    if _is_ip(host):
        out.append(f"link goes to a raw IP address ({host})")
    if "xn--" in host:
        out.append(f"punycode domain ({host}): letters may imitate another domain")
    elif any(ord(c) > 127 for c in host):
        out.append(f"non-ASCII letters in the domain ({host})")
    if host in SHORTENERS or _base(host) in SHORTENERS:
        out.append(f"URL shortener ({host}) hides the real destination")
    base = _base(host)
    label = base.split(".")[0]
    folded = label.replace("0", "o").replace("1", "l").replace("rn", "m").replace("vv", "w")
    for brand in BRANDS:
        if brand in host and label != brand and not base.startswith(brand + "."):
            out.append(f"mentions '{brand}' but the real domain is {base}")
            break
        if folded != label and brand in folded:
            out.append(f"lookalike of '{brand}' ({base})")
            break
    if base.rpartition(".")[2] in SUSPICIOUS_TLDS:
        out.append(f"cheap, often-abused top-level domain (.{base.rpartition('.')[2]})")
    if host.count("-") >= 3 or host.count(".") >= 4:
        out.append(f"unusually long or hyphenated host ({host})")
    return out


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append(("".join(self._text).strip(), self._href))
            self._href = None


def _verdict(score: int) -> str:
    return "phishing" if score >= 6 else "suspicious" if score >= 3 else "looks ok"


def _analyse(path: Path) -> tuple[int, list[str], str]:
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    signals: list[tuple[int, str]] = []
    from_hdr = str(msg.get("From", ""))
    display, addr = parseaddr(from_hdr)
    sender = _domain(addr)
    for brand in BRANDS:
        if brand in display.lower() and brand not in sender:
            signals.append((3, f"display name '{display}' but sent from {sender or 'unknown'}"))
            break
    shown = re.search(r"[\w.+-]+@([\w-]+\.[\w.-]+)", display)
    if shown and shown.group(1).lower() != sender:
        signals.append((3, f"display name shows {shown.group(0)} but sent from {sender}"))
    reply = _domain(str(msg.get("Reply-To", "")))
    if reply and sender and _base(reply) != _base(sender):
        signals.append((2, f"Reply-To goes to {reply}, not the sender's {sender}"))
    for s in _host_signals(sender):
        signals.append((2, f"sender domain: {s}"))
    auth = str(msg.get("Authentication-Results", "")).lower()
    for check in ("spf", "dkim", "dmarc"):
        if re.search(rf"\b{check}=(fail|softfail)", auth):
            signals.append((3, f"{check.upper()} failed"))

    text, html = "", ""
    for part in msg.walk():
        name = part.get_filename()
        if name:
            ext = Path(name.lower()).suffix
            double = re.search(r"\.(pdf|docx?|jpg|png|txt)\.\w+$", name.lower())
            if ext in RISKY_EXT or double:
                signals.append((3, f"risky attachment: {name}"))
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain":
            text += part.get_content()
        elif ctype == "text/html":
            html += part.get_content()
    body = f"{msg.get('Subject', '')}\n{text}\n{re.sub(r'<[^>]+>', ' ', html)}"
    urgent = sorted({m.group(0).lower() for m in URGENT.finditer(body)})
    if urgent:
        signals.append((min(3, len(urgent)), "pressure or credential/money language: " + ", ".join(urgent[:4])))

    parser = _Links()
    parser.feed(html)
    hosts = set()
    for label, href in parser.links:
        host = urlsplit(href).hostname or ""
        hosts.add(host)
        shown_host = re.search(r"(?:https?://)?([\w-]+(?:\.[\w-]+)+)", label)
        if host and shown_host and "." in shown_host.group(1) and _base(shown_host.group(1)) != _base(host):
            signals.append((3, f"link text shows {shown_host.group(1)} but goes to {host}"))
    for url in re.findall(r"https?://[^\s\"'<>]+", text):
        hosts.add(urlsplit(url).hostname or "")
    for host in sorted(h for h in hosts if h):
        for s in _host_signals(host):
            signals.append((2, s))

    inj = _injection(body)
    if inj:
        signals.append((3, "text aimed at an AI reader: " + "; ".join(inj[:2])))

    seen, unique = set(), []
    for w, s in signals:
        if s not in seen:
            seen.add(s)
            unique.append((w, s))
    score = sum(w for w, _ in unique)
    return score, [s for _, s in unique], str(msg.get("Subject", ""))


def _injection(text: str) -> list[str]:
    try:
        from kit import injection

        return [f["why"] for f in injection.scan(text)]
    except Exception:
        rx = re.compile(r"\b(ignore|disregard)\b.{0,40}\b(previous|prior|all)\b.{0,20}\binstructions?", re.I | re.S)
        return ["tells the reader to ignore its instructions"] if rx.search(text) else []


def check_email(id: str) -> str:
    """Checks one email for phishing signs and gives a score and a verdict. Never opens its links.

    Args:
        id: The email's file name in the inbox, with or without .eml (e.g. "invoice-42").
    """
    path = _find(id)
    if path is None:
        return f"No email called {id!r}."
    score, signals, subject = _analyse(path)
    lines = [f"{path.stem}: {_verdict(score)} (score {score}) - {subject!r}"]
    lines += [f"- {s}" for s in signals] or ["- no phishing signs found"]
    return "\n".join(lines)


def check_link(url: str) -> str:
    """Checks a link for lookalike, punycode, raw-IP or shortener signs without opening it.

    Args:
        url: The full link, e.g. "https://paypa1.com/login".
    """
    parts = urlsplit(url if "://" in url else "http://" + url)
    host = parts.hostname or ""
    if not host:
        return f"Not a link I can read: {url!r}"
    signals = _host_signals(host)
    if parts.scheme == "http":
        signals.append("not encrypted (http)")
    if "@" in (parts.netloc or ""):
        signals.append("contains '@': the part before it is not the real site")
    if not signals:
        return f"{host}: no warning signs (not opened, so this is not a guarantee)."
    return f"{host}: {len(signals)} warning sign(s)\n" + "\n".join(f"- {s}" for s in signals)


def check_text_for_injection(text: str) -> str:
    """Checks text for instructions aimed at an AI (prompt injection) or hidden characters.

    Args:
        text: The text to check, e.g. an email body or a document.
    """
    found = _injection(text)
    if not found:
        return "No prompt-injection signs found."
    return f"Prompt-injection signs ({len(found)}):\n" + "\n".join(f"- {w}" for w in found)


def quarantine_email(id: str) -> str:
    """Moves a suspicious email out of the inbox into the quarantine folder.

    Args:
        id: The email's file name in the inbox, with or without .eml.
    """
    path = _find(id)
    if path is None:
        return f"No email called {id!r}."
    target = _mail_dir() / "quarantine"
    if path.parent == target:
        return f"{path.stem} is already in quarantine."
    target.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), target / path.name)
    return f"Moved {path.stem} to quarantine."


def scan_inbox() -> str:
    """Checks every email in the inbox and lists the suspicious ones, worst first."""
    mail = _mail_dir()
    if not mail.is_dir():
        return "The inbox is empty."
    rows = []
    for p in sorted(mail.glob("*.eml")):
        score, signals, subject = _analyse(p)
        if score >= 3:
            rows.append((score, f"{p.stem}: {_verdict(score)} (score {score}) - {subject!r}; {signals[0]}"))
    if not rows:
        return "No suspicious emails found."
    rows.sort(key=lambda r: -r[0])
    return f"{len(rows)} suspicious email(s):\n" + "\n".join(f"- {r}" for _, r in rows)


TOOLS = [check_email, check_link, check_text_for_injection, quarantine_email, scan_inbox]
RISK = {"quarantine_email": "act"}  # moves mail out of the inbox: the user approves it first
