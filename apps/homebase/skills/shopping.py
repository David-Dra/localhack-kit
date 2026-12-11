"""Shopping skill: a shopping list, orders and parcels from the inbox, receipts and bill splitting."""

import re
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

GROUP = "shopping"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

_ORDER_WORDS = ("order", "bestellung", "shipped", "shipping", "dispatched", "versand", "delivery", "tracking")
_SHIP_WORDS = ("shipped", "shipping", "dispatched", "versand", "on its way", "tracking")
_MONEY = r"(\d+(?:[.,]\d{1,2})?)"


def _list_file() -> Path:
    return SANDBOX / "shopping.md"


def _read_list() -> list[str]:
    path = _list_file()
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith(("- [ ] ", "- [x] ")):
            items.append(line[6:].strip())
        elif line.startswith("- "):
            items.append(line[2:].strip())
    return [i for i in items if i]


def _write_list(items: list[str]) -> None:
    path = _list_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "# Shopping list\n\n" + "".join(f"- [ ] {i}\n" for i in items)
    path.write_text(body, encoding="utf-8")


def add_to_list(items: str) -> str:
    """Add items to the shopping list.

    Args:
        items: One or more items, separated by commas or new lines, e.g. "milk, 2 eggs".
    """
    current = _read_list()
    known = {i.lower() for i in current}
    added = []
    for raw in re.split(r"[,\n]", items):
        item = raw.strip(" -\t")
        if item and item.lower() not in known:
            current.append(item)
            known.add(item.lower())
            added.append(item)
    _write_list(current)
    if not added:
        return "Nothing new to add."
    return f"Added {', '.join(added)}. The list has {len(current)} items."


def show_list() -> str:
    """Show the shopping list."""
    items = _read_list()
    if not items:
        return "The shopping list is empty."
    return "Shopping list:\n" + "\n".join(f"- {i}" for i in items)


def remove_from_list(item: str) -> str:
    """Remove an item from the shopping list (bought or no longer needed).

    Args:
        item: The item to remove; case does not matter and a part of the name is enough.
    """
    items = _read_list()
    needle = item.strip().lower()
    match = [i for i in items if i.lower() == needle] or [i for i in items if needle and needle in i.lower()]
    if not match:
        return f"'{item}' is not on the list."
    items.remove(match[0])
    _write_list(items)
    return f"Removed {match[0]}. {len(items)} items left."


def _mails() -> list[dict]:
    mail_dir = SANDBOX / "mail"
    out = []
    for path in sorted(mail_dir.glob("*.eml")) if mail_dir.is_dir() else []:
        with path.open("rb") as fh:
            msg = BytesParser(policy=policy.default).parse(fh)
        part = msg.get_body(preferencelist=("plain",))
        body = part.get_content() if part else ""
        name, addr = parseaddr(str(msg.get("From", "")))
        try:
            date = parsedate_to_datetime(str(msg.get("Date"))) if msg.get("Date") else None
        except (TypeError, ValueError):
            date = None
        out.append(
            {
                "file": path.name,
                "subject": str(msg.get("Subject", "")),
                "shop": name or addr.split("@")[-1],
                "date": date,
                "body": body,
            }
        )
    return out


def _field(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip() if m else ""


def _parse_order(mail: dict) -> dict:
    body = mail["body"]
    text = mail["subject"] + "\n" + body
    items = [m.group(1).strip() for m in re.finditer(r"^\s*[-*•]\s*(.+?)\s*$", body, re.MULTILINE)]
    return {
        "shop": mail["shop"],
        "order": _field(r"order\s*(?:no\.?|number|#|nr\.?)?\s*[:#]?\s*([A-Z0-9-]{4,})", text),
        "items": items,
        "total": _field(r"^\s*(?:order\s+)?total\s*:?\s*(.+)$", body),
        "tracking": _field(r"tracking\s*(?:number|no\.?|#|id)?\s*:?\s*([A-Z0-9]{8,})", text),
        "delivery": _field(r"(?:estimated\s+)?(?:delivery|arriving|arrives)(?:\s+date)?\s*:\s*(.+)$", body),
        "shipping": any(w in text.lower() for w in _SHIP_WORDS),
        "date": mail["date"],
        "file": mail["file"],
    }


def _order_mails() -> list[dict]:
    found = []
    for mail in _mails():
        text = (mail["subject"] + " " + mail["body"][:400]).lower()
        if any(w in text for w in _ORDER_WORDS):
            found.append(_parse_order(mail))
    return found


def orders() -> str:
    """List order and shipping confirmation mails: shop, items, total, tracking number and delivery date."""
    found = _order_mails()
    if not found:
        return "No order or shipping mails found."
    lines = []
    for o in found:
        kind = "shipped" if o["shipping"] else "ordered"
        parts = [f"{o['shop']} ({kind}" + (f", order {o['order']})" if o["order"] else ")")]
        if o["items"]:
            parts.append("items: " + "; ".join(o["items"]))
        if o["total"]:
            parts.append(f"total: {o['total']}")
        if o["tracking"]:
            parts.append(f"tracking: {o['tracking']}")
        if o["delivery"]:
            parts.append(f"delivery: {o['delivery']}")
        lines.append("- " + " | ".join(parts))
    return f"{len(found)} order mails:\n" + "\n".join(lines)


def parcel_status(order: str) -> str:
    """Tell where a parcel is, from the latest shipping mail for that order.

    Args:
        order: The order number, the shop name or the tracking number.
    """
    needle = order.strip().lower()
    hits = [
        o
        for o in _order_mails()
        if o["shipping"]
        and needle
        and (needle in o["order"].lower() or needle in o["shop"].lower() or needle in o["tracking"].lower())
    ]
    if not hits:
        return f"No shipping mail found for '{order}'."
    hits.sort(key=lambda o: (o["date"] is not None, o["date"].timestamp() if o["date"] else 0, o["file"]))
    o = hits[-1]
    status = _field(r"^\s*status\s*:\s*(.+)$", next(m["body"] for m in _mails() if m["file"] == o["file"]))
    out = f"{o['shop']}" + (f" order {o['order']}" if o["order"] else "") + ": shipped"
    if status:
        out += f", status: {status}"
    if o["tracking"]:
        out += f", tracking {o['tracking']}"
    if o["delivery"]:
        out += f", expected {o['delivery']}"
    return out + f" (from {o['file']})."


def _num(text: str) -> float:
    return float(text.replace(",", "."))


def receipt_items(text: str) -> str:
    """Parse a receipt into lines (item, quantity, price) and check the printed total.

    Args:
        text: The receipt text, one item per line, e.g. "2 x Milk 2.40" or "Bread 3,10".
    """
    rows = []
    printed_total = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m_total = re.match(r"^(?:total|sum|summe|gesamt)\b\D*" + _MONEY, line, re.IGNORECASE)
        if m_total:
            printed_total = _num(m_total.group(1))
            continue
        m = re.match(r"^(?:(\d+)\s*[x×*]\s*)?(.+?)\s+[€$£]?\s*" + _MONEY + r"\s*(?:€|EUR|\$|£)?$", line, re.IGNORECASE)
        if not m:
            continue
        name = m.group(2).strip(" .:-")
        if re.match(r"^(subtotal|tax|vat|mwst|change|cash|card)\b", name, re.IGNORECASE):
            continue
        rows.append((name, int(m.group(1) or 1), _num(m.group(3))))
    if not rows:
        return "No item lines found on the receipt."
    computed = round(sum(p for _, _, p in rows), 2)
    out = [f"- {name}: {qty} x, {price:.2f}" for name, qty, price in rows]
    out.append(f"Sum of lines: {computed:.2f}")
    if printed_total is not None:
        if abs(printed_total - computed) < 0.005:
            out.append(f"Printed total {printed_total:.2f} matches.")
        else:
            out.append(f"Printed total {printed_total:.2f} does NOT match (off by {printed_total - computed:+.2f}).")
    return "\n".join(out)


def split_bill(total: float, people: int, tip_percent: float = 0.0) -> str:
    """Split a bill evenly, with an optional tip.

    Args:
        total: The bill amount before tip.
        people: How many people share it.
        tip_percent: Tip in percent of the total, e.g. 10 for 10 %.
    """
    if people < 1:
        return "Need at least one person."
    if total < 0 or tip_percent < 0:
        return "Total and tip must not be negative."
    cents = round(total * (1 + tip_percent / 100) * 100)
    share, rest = divmod(cents, people)
    out = f"Total with {tip_percent:g}% tip: {cents / 100:.2f}. Each of {people} pays {share / 100:.2f}"
    if rest:
        out += f"; {rest} of them pay {(share + 1) / 100:.2f} so it adds up"
    return out + "."


TOOLS = [add_to_list, show_list, remove_from_list, orders, parcel_status, receipt_items, split_bill]
RISK = {"add_to_list": "prepare", "remove_from_list": "prepare"}
