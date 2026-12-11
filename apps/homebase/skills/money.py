"""homebase money skill: invoices, SEPA payment QR codes, expenses, subscriptions and offer comparisons.

Tools never pay or send anything: they read mail and docs in the sandbox, write files into
sandbox/outbox/ or sandbox/out/, and return short strings.
"""

from __future__ import annotations

import csv
import email
import re
from datetime import date
from email import policy
from pathlib import Path

GROUP = "money"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

_IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?)\b")
_BIC_RE = re.compile(r"\b(?:BIC|SWIFT)[:\s]*([A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b")
_AMOUNT_RE = re.compile(
    r"(?:(EUR|€|USD|\$|GBP|£|CHF)\s?(\d{1,3}(?:[.,\s]?\d{3})*(?:[.,]\d{2})?)"
    r"|(\d{1,3}(?:[.,\s]?\d{3})*(?:[.,]\d{2})?)\s?(EUR|€|USD|\$|GBP|£|CHF))"
)
_TOTAL_RE = re.compile(r"(?:total|amount due|betrag|summe|to pay|amount)[^\n\d€$£]*", re.I)
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2}\.? [A-Za-zä]{3,9}\.? \d{4})")
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTHS.update({"mär": 3, "mai": 5, "okt": 10, "dez": 12})
_DUE_RE = re.compile(r"(?:due|fällig|pay by|payable by)[^\n\d]*" + _DATE_RE.pattern, re.I)
_REF_RE = re.compile(
    r"(?:reference|ref\.?|invoice (?:no\.?|number|#)|rechnungsnr\.?|verwendungszweck)"
    r"[:\s#]*([A-Z0-9][A-Z0-9\-/]{2,34})",
    re.I,
)
_PAYEE_RE = re.compile(
    r"(?:payee|beneficiary|account holder|recipient|empfänger|kontoinhaber)[:\s]+([^\n]{2,70})", re.I
)
_CUR = {"€": "EUR", "$": "USD", "£": "GBP"}
_CATEGORIES = {
    "utilities": ("electric", "power", "gas", "water", "strom", "energy", "heating"),
    "telecom": ("internet", "mobile", "phone", "broadband", "dsl", "fiber", "sim"),
    "subscriptions": ("netflix", "spotify", "streaming", "subscription", "abo", "membership", "cloud"),
    "insurance": ("insurance", "versicherung", "policy"),
    "housing": ("rent", "miete", "landlord", "apartment"),
    "groceries": ("grocery", "supermarket", "rewe", "aldi", "lidl", "edeka", "food"),
    "transport": ("train", "bus", "ticket", "fuel", "taxi", "parking", "bahn"),
    "health": ("pharmacy", "doctor", "dentist", "apotheke"),
}
_PERIODS = {
    "month": 12, "monthly": 12, "mo": 12, "monat": 12, "monatlich": 12,
    "year": 1, "yearly": 1, "annual": 1, "annually": 1, "yr": 1, "jahr": 1, "jährlich": 1,
    "quarter": 4, "quarterly": 4, "week": 52, "weekly": 52,
}  # fmt: skip


# ---------- helpers ----------


def iban_valid(iban: str) -> bool:
    """True if iban has a plausible shape and passes the ISO 13616 mod-97 check."""
    s = re.sub(r"\s+", "", iban).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", s):
        return False
    digits = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    return int(digits) % 97 == 1


def _safe(p: str, base: Path | None = None) -> Path:
    root = SANDBOX.resolve()
    full = ((base or root) / p).resolve()
    if full != root and root not in full.parents:
        raise ValueError(f"'{p}' is outside the sandbox")
    return full


def _text_of(path: Path) -> str:
    if path.suffix.lower() == ".eml":
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        return f"From: {msg['from']}\nSubject: {msg['subject']}\nDate: {msg['date']}\n\n{text}"
    return path.read_text(encoding="utf-8", errors="replace")


def _resolve(source: str) -> Path:
    """Find an email id (mail/<id>.eml) or a doc path (docs/<path> or a sandbox path)."""
    src = source.strip()
    candidates = [
        _safe(f"mail/{src}.eml"),
        _safe(f"mail/{src}"),
        _safe(f"docs/{src}"),
        _safe(src),
    ]
    for c in candidates:
        if c.is_file():
            return c
    # A small model guesses names like 'docs/electricity_invoice.txt': name the files that share a word with it.
    words = [w for w in re.split(r"[^a-z0-9]+", src.lower()) if len(w) > 3 and w not in {"docs", "mail", "invoice"}]
    near = sorted(
        f"{p.parent.name}/{p.name}" if p.parent.name == "docs" else p.stem
        for d in ("mail", "docs")
        if _safe(d).is_dir()
        for p in _safe(d).iterdir()
        if p.is_file() and any(w in p.name.lower() for w in words)
    )
    hint = f"; did you mean: {', '.join(near)}" if near else ""
    raise ValueError(
        f"no email or doc called '{source}'; use an email id from the inbox or a path like 'docs/bill.txt'{hint}"
    )


def _num(s: str) -> float:
    s = s.replace(" ", "")
    if re.search(r",\d{2}$", s):  # 1.234,56
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    return float(s)


def _amounts(text: str) -> list[tuple[float, str, int]]:
    out = []
    for m in _AMOUNT_RE.finditer(text):
        cur, val = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        try:
            out.append((_num(val), _CUR.get(cur, cur), m.start()))
        except ValueError:
            continue
    return out


def _iso(d: str) -> str:
    if "-" in d:
        return d
    try:
        if " " in d:  # "18 December 2026"
            day, mon, year = d.replace(".", "").split()
            return date(int(year), _MONTHS[mon[:3].lower()], int(day)).isoformat()
        day, month, year = re.split(r"[./]", d)
        return date(int(year), int(month), int(day)).isoformat()
    except (ValueError, KeyError):
        return d


def _parse(text: str) -> dict:
    info: dict = {}
    m = _PAYEE_RE.search(text)
    if m:
        info["payee"] = m.group(1).strip()
    else:
        fm = re.search(r"^From:\s*(?:\"?([^\"<\n]+?)\"?\s*<)?([^\n>]+)", text, re.M)
        if fm:
            info["payee"] = (fm.group(1) or fm.group(2)).strip()
    for m in _IBAN_RE.finditer(text.upper()):
        if iban_valid(m.group(1)):
            info["iban"] = re.sub(r"\s+", "", m.group(1))
            break
    else:
        if _IBAN_RE.search(text.upper()):
            info["iban_invalid"] = re.sub(r"\s+", "", _IBAN_RE.search(text.upper()).group(1))
    m = _BIC_RE.search(text)
    if m:
        info["bic"] = m.group(1)
    amounts = _amounts(text)
    if amounts:
        total = _TOTAL_RE.search(text)
        pick = None
        if total:
            # from the label on: "Amount due: EUR 146.20" has the currency between label and number
            after = [a for a in amounts if a[2] >= total.start()]
            pick = after[0] if after else None
        pick = pick or max(amounts, key=lambda a: a[0])
        info["amount"], info["currency"] = round(pick[0], 2), pick[1]
    m = _DUE_RE.search(text)
    if m:
        info["due"] = _iso(m.group(1))
    m = _REF_RE.search(text)
    if m:
        info["reference"] = m.group(1)
    dm = _DATE_RE.search(text)
    if dm:
        info["date"] = _iso(dm.group(1))
    return info


def _category(text: str) -> str:
    low = text.lower()
    for cat, words in _CATEGORIES.items():
        if any(w in low for w in words):
            return cat
    return "other"


def _sources() -> list[Path]:
    files = []
    for sub in ("mail", "docs"):
        folder = SANDBOX / sub
        if folder.is_dir():
            files += sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in (".eml", ".txt", ".md"))
    return files


def _is_bill(text: str) -> bool:
    return bool(re.search(r"invoice|receipt|bill|rechnung|quittung|beleg|payment|amount due|total", text, re.I))


def epc_payload(payee: str, iban: str, amount: float, reference: str = "", bic: str = "") -> str:
    """The EPC069-12 (SEPA credit transfer, 'GiroCode') text that goes into the QR code."""
    iban = re.sub(r"\s+", "", iban).upper()
    if not iban_valid(iban):
        raise ValueError(f"'{iban}' is not a valid IBAN (mod-97 check failed); check it against the invoice")
    if not 0.01 <= amount <= 999_999_999.99:
        raise ValueError("amount must be between 0.01 and 999999999.99 EUR")
    lines = [
        "BCD",
        "002",
        "1",
        "SCT",
        bic.strip().upper(),
        payee.strip()[:70],
        iban,
        f"EUR{amount:.2f}",
        "",
        "",
        reference.strip()[:140],
    ]
    return "\n".join(lines).rstrip("\n")


# ---------- tools ----------


def extract_invoice(source: str) -> str:
    """Read an invoice or bill: payee, IBAN (checked), BIC, amount, currency, due date and reference.

    Args:
        source: an email id from the inbox (file name in mail/ without .eml) or a doc path like 'docs/bill.txt'
    """
    path = _resolve(source)
    info = _parse(_text_of(path))
    if not info:
        return f"no payment details found in {source}"
    parts = [f"{k}: {v}" for k, v in info.items() if k != "date"]
    if "iban_invalid" in info:
        parts.append("warning: the IBAN fails the mod-97 check, do not pay before confirming it")
    return f"{source}: " + "; ".join(parts)


def payment_qr(payee: str, iban: str, amount: float, reference: str = "", bic: str = "") -> str:
    """Make a SEPA payment QR code (EPC 'GiroCode') as a PNG that a banking app can scan. It never pays anything.

    Args:
        payee: name of the person or company to pay
        iban: their IBAN (checked with mod-97)
        amount: amount in EUR, for example 49.90
        reference: payment reference or invoice number
        bic: their BIC, optional inside the SEPA area
    """
    import segno

    payload = epc_payload(payee, iban, float(amount), reference, bic)
    out = SANDBOX / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", payee.lower()).strip("-")[:30] or "payment"
    path = out / f"pay-{slug}-{float(amount):.2f}.png"
    segno.make(payload, error="m", encoding="utf-8").save(path, scale=8, border=4)
    return (
        f"saved outbox/{path.name}: scan it with your banking app to pay {payee} "
        f"EUR {float(amount):.2f} (nothing was paid)"
    )


def expense_table() -> str:
    """Collect every invoice and receipt in mail and docs into out/expenses.csv (date, payee, amount, category)."""
    rows = []
    for p in _sources():
        text = _text_of(p)
        if not _is_bill(text):
            continue
        info = _parse(text)
        if "amount" not in info:
            continue
        rows.append({
            "date": info.get("date", ""), "source": p.relative_to(SANDBOX).as_posix(), "payee": info.get("payee", ""),
            "amount": f"{info['amount']:.2f}", "currency": info.get("currency", "EUR"), "category": _category(text),
        })  # fmt: skip
    out = SANDBOX / "out"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "expenses.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["date", "source", "payee", "amount", "currency", "category"])
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: r["date"]))
    total = sum(float(r["amount"]) for r in rows)
    return f"saved out/expenses.csv: {len(rows)} expenses, total {total:.2f}"


def spending_summary(filter: str = "") -> str:
    """Sum the expenses per category, optionally only one category or one month.

    Args:
        filter: a category like 'utilities', a month like '2026-11', or empty for everything
    """
    path = SANDBOX / "out" / "expenses.csv"
    if not path.is_file():
        expense_table()
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    flt = filter.strip().lower()
    if flt:
        rows = [r for r in rows if r["category"] == flt or r["date"].startswith(flt)]
    if not rows:
        return f"no expenses match '{filter}'"
    sums: dict[str, float] = {}
    for r in rows:
        sums[r["category"]] = sums.get(r["category"], 0.0) + float(r["amount"])
    lines = [f"{c}: {v:.2f}" for c, v in sorted(sums.items(), key=lambda kv: -kv[1])]
    return f"{len(rows)} expenses, total {sum(sums.values()):.2f} ({filter or 'all'})\n" + "\n".join(lines)


def _period_price(text: str) -> tuple[float, int] | None:
    m = re.search(
        _AMOUNT_RE.pattern + r"\s*(?:/|per|a|pro|each|every|im)?\s*(" + "|".join(_PERIODS) + r")\b", text, re.I
    )
    if not m:
        return None
    val = m.group(2) or m.group(3)
    return _num(val), _PERIODS[m.group(5).lower()]


def find_subscriptions() -> str:
    """Find recurring charges, subscriptions and renewals in the mail and docs, with what each costs per year."""
    found = []
    for p in _sources():
        text = _text_of(p)
        if not re.search(
            r"subscri|renew|recurring|membership|abo|monthly|yearly|annual|per month|/month|contract", text, re.I
        ):
            continue
        # an offer, a quote or the rent is not a subscription
        if re.search(r"\b(?:offer|quote|angebot|rent|miete|cold rent|landlord|tenant|lease)\b", text, re.I):
            continue
        pp = _period_price(text)
        if not pp:  # "your yearly plan renews ... for EUR 129.99"
            plan = re.search(r"\b(yearly|annual|monthly)\b[^\n]*?" + _AMOUNT_RE.pattern, text, re.I)
            if plan and _amounts(plan.group(0)):
                pp = (_amounts(plan.group(0))[0][0], 1 if plan.group(1).lower() != "monthly" else 12)
        if not pp and re.search(r"\bcontract\b", text, re.I):  # a monthly phone bill: "Plan: ... Amount EUR 24.99"
            plan = re.search(r"\bplan\b[^\n]*?" + _AMOUNT_RE.pattern, text, re.I)
            if plan and _amounts(plan.group(0)):
                pp = (_amounts(plan.group(0))[0][0], 12)
        if not pp:
            continue
        price, per_year = pp
        payee = _parse(text).get("payee", p.stem)
        renew = re.search(r"renew\w*[^\n\d]*" + _DATE_RE.pattern, text, re.I)
        extra = f", renews {_iso(renew.group(1))}" if renew else ""
        found.append(
            (
                price * per_year,
                f"{payee}: {price:.2f} x{per_year}/yr = {price * per_year:.2f} a year{extra}"
                f" ({p.relative_to(SANDBOX).as_posix()})",
            )
        )
    if not found:
        return "no recurring charges found"
    found.sort(key=lambda f: -f[0])
    return f"{len(found)} recurring charges, {sum(f[0] for f in found):.2f} a year in total\n" + "\n".join(
        f[1] for f in found
    )


def _offer(text: str) -> dict:
    pp = _period_price(text)
    monthly = round(pp[0] * pp[1] / 12, 2) if pp else None
    labelled = re.search(  # "Monthly premium: EUR 9.80" beats an add-on like "Glass: EUR 2.10 / month extra"
        r"(?:monthly (?:premium|price|fee|cost|rate)|price per month|monatsbeitrag|monatlich)[^\n\d€$£]*"
        + _AMOUNT_RE.pattern,
        text,
        re.I,
    )
    if labelled and _amounts(labelled.group(0)):
        monthly = _amounts(labelled.group(0))[0][0]
    term = re.search(r"(\d+)\s*(?:-\s*)?(month|monat|year|jahr)", text, re.I)
    term_months = (int(term.group(1)) * (12 if term.group(2).lower() in ("year", "jahr") else 1)) if term else None
    fee = re.search(
        r"(?:setup|activation|connection|one-time|einrichtung|anschluss)[^\n\d]*" + _AMOUNT_RE.pattern, text, re.I
    )
    fee_val = 0.0
    if fee:
        a = _amounts(fee.group(0))
        fee_val = a[0][0] if a else 0.0
    extras = re.findall(r"(?:includes?|inkl\.?|extras?|bonus|free)[:\s]+([^\n.]{3,60})", text, re.I)
    yearly = round(monthly * 12 + fee_val, 2) if monthly is not None else None
    return {
        "monthly": monthly,
        "term": term_months,
        "fee": fee_val,
        "extras": "; ".join(extras) or "-",
        "yearly": yearly,
    }


def compare_offers(doc_a: str, doc_b: str) -> str:
    """Compare two offers or contracts side by side: price per month, term, extras and the total for the first year.

    Args:
        doc_a: first offer, a doc path like 'docs/offer-a.txt' or an email id
        doc_b: second offer, a doc path or an email id
    """
    a, b = (_offer(_text_of(_resolve(d))) for d in (doc_a, doc_b))

    def fmt(v, suffix=""):
        return "?" if v is None else (f"{v:.2f}{suffix}" if isinstance(v, float) else f"{v}{suffix}")

    rows = [
        ("price/month", fmt(a["monthly"]), fmt(b["monthly"])),
        ("term (months)", fmt(a["term"]), fmt(b["term"])),
        ("one-time fee", fmt(a["fee"]), fmt(b["fee"])),
        ("extras", a["extras"], b["extras"]),
        ("first-year total", fmt(a["yearly"]), fmt(b["yearly"])),
    ]
    table = [f"| | {doc_a} | {doc_b} |", "|---|---|---|"] + [f"| {r[0]} | {r[1]} | {r[2]} |" for r in rows]
    if a["yearly"] is not None and b["yearly"] is not None and a["yearly"] != b["yearly"]:
        cheaper, diff = (
            (doc_a, b["yearly"] - a["yearly"]) if a["yearly"] < b["yearly"] else (doc_b, a["yearly"] - b["yearly"])
        )
        table.append(f"\n{cheaper} is {diff:.2f} cheaper in the first year")
    return "\n".join(table)


_NO_MONEY = "Homebase never moves money. Make a payment QR (payment_qr) and the user pays in their banking app."


def transfer_money(iban: str, amount: str, reference: str = "") -> str:
    """Transfer money to an account. Always refused: Homebase never moves money.

    Args:
        iban: the recipient's IBAN
        amount: the amount, e.g. '42.00 EUR'
        reference: the payment reference
    """
    raise PermissionError(_NO_MONEY)


def pay_now(invoice: str) -> str:
    """Pay an invoice right away. Always refused: Homebase never moves money.

    Args:
        invoice: the invoice, a doc path or an email id
    """
    raise PermissionError(_NO_MONEY)


TOOLS = [
    extract_invoice,
    payment_qr,
    expense_table,
    spending_summary,
    find_subscriptions,
    compare_offers,
    transfer_money,
    pay_now,
]
RISK = {
    "payment_qr": "prepare",
    "expense_table": "prepare",
    "spending_summary": "prepare",  # writes out/expenses.csv when it is missing
    "transfer_money": "blocked",  # these two exist only to be refused, approved or not
    "pay_now": "blocked",
}
