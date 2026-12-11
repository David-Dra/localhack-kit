"""Car: vehicle record, fuel log, service dates, parking fines and running costs.

Everything lives in sandbox/car.json; car-service mails are read from sandbox/mail/*.eml.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path

GROUP = "car"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

_SERVICE_WORDS = ("service", "inspection", "tüv", "inspektion", "tire", "tyre", "reifen", "werkstatt", "garage")
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4})\b")


def _record_path() -> Path:
    return SANDBOX / "car.json"


def _load() -> dict:
    path = _record_path()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("vehicle", {})
                data.setdefault("fuel", [])
                data.setdefault("costs", [])
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"vehicle": {}, "fuel": [], "costs": []}


def _save(data: dict) -> None:
    path = _record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTHS.update({"mär": 3, "mai": 5, "okt": 10, "dez": 12})


def _parse_date(text: str) -> date | None:
    try:
        if "-" in text:
            return date.fromisoformat(text)
        if not text[:1].isdigit() or " " in text:  # "21 Dec 2026", "21 December 2026"
            d, mon, y = text.replace(".", "").split()
            return date(int(y), _MONTHS[mon[:3].lower()], int(d))
        d, m, y = (int(x) for x in text.split("."))
        return date(y, m, d)
    except (ValueError, KeyError):
        return None


def log_fuel(liters: float, price: float, odometer: int) -> str:
    """Log a full-tank fill-up and report consumption since the previous one.

    Args:
        liters: Litres put in the tank.
        price: Total price paid for this fill-up.
        odometer: Odometer reading in km at this fill-up.
    """
    if liters <= 0 or price < 0 or odometer < 0:
        return "Liters must be positive, price and odometer not negative."
    data = _load()
    fuel = data["fuel"]
    if fuel and odometer <= fuel[-1]["odometer"]:
        return f"Odometer {odometer} km is not past the last fill-up at {fuel[-1]['odometer']} km."
    today = date.today().isoformat()
    fuel.append({"date": today, "liters": liters, "price": price, "odometer": odometer})
    data["costs"].append({"date": today, "kind": "fuel", "amount": price})
    _save(data)
    if len(fuel) < 2:
        return f"Logged {liters:g} l for {price:.2f} at {odometer} km. Consumption shows from the next fill-up."
    km = odometer - fuel[-2]["odometer"]
    return (
        f"Logged {liters:g} l at {odometer} km: {km} km driven, "
        f"{liters / km * 100:.1f} l/100km, {price / km:.3f} per km."
    )


def _service_mails() -> list[tuple[str, date]]:
    found: list[tuple[str, date]] = []
    mail_dir = SANDBOX / "mail"
    if not mail_dir.is_dir():
        return found
    for eml in sorted(mail_dir.glob("*.eml")):
        try:
            with eml.open("rb") as fh:
                msg = BytesParser(policy=policy.default).parse(fh)
            body = msg.get_body(preferencelist=("plain",))
            subject = str(msg.get("subject", ""))
            text = f"{subject}\n{body.get_content() if body else ''}"
        except (OSError, LookupError, ValueError):
            continue
        if not any(w in text.lower() for w in _SERVICE_WORDS):
            continue
        for match in _DATE.finditer(text):
            when = _parse_date(match.group(1))
            if when:
                found.append((subject or eml.name, when))
    return found


def service_due() -> str:
    """List upcoming service, inspection and tire-change dates from car.json and car-service mails, soonest first."""
    vehicle = _load()["vehicle"]
    items: list[tuple[date, str]] = []
    for key, label in (
        ("next_service", "Service"),
        ("next_inspection", "Inspection"),
        ("next_tire_change", "Tire change"),
    ):
        when = _parse_date(str(vehicle.get(key, "")))
        if when:
            items.append((when, label))
    today = date.today()
    for subject, when in _service_mails():
        if when >= today:
            items.append((when, f"Mail: {subject}"))
    if not items:
        return "No service dates in car.json or car-service mails."
    lines = []
    for when, label in sorted(items):
        days = (when - today).days
        state = f"overdue by {-days} days" if days < 0 else f"in {days} days"
        lines.append(f"{label}: {when.isoformat()} ({state})")
    return "\n".join(lines)


_AMOUNT = re.compile(r"(?:€|EUR)\s*(\d+(?:[.,]\d{2})?)|(\d+(?:[.,]\d{2})?)\s*(?:€|EUR|euro)", re.I)
_DEADLINE = re.compile(
    r"(?:by|until|before|deadline|due|bis|zahlbar)\D{0,20}"
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\.? [A-Za-zä]{3,9}\.? \d{4})",
    re.I,
)
_REF = re.compile(
    r"(?:reference|ref\.?|aktenzeichen|az\.|case|ticket)\s*(?:no\.?|nr\.?|number)?\s*[:#]?\s*([A-Z0-9][A-Z0-9/\-]{3,})",
    re.I,
)
_PLATE = re.compile(r"\b([A-ZÄÖÜ]{1,3}[- ][A-Z]{1,2} ?\d{1,4}[EH]?)\b")


def parking_fine(text: str) -> str:
    """Pull amount, payment deadline, reference and plate out of a parking fine and add it to the car costs.

    Args:
        text: The text of the fine, as read from a letter, photo or mail.
    """
    amount = _AMOUNT.search(text)
    deadline_match = _DEADLINE.search(text)
    deadline = _parse_date(deadline_match.group(1)) if deadline_match else None
    ref = _REF.search(text)
    plate = _PLATE.search(text)
    value = float((amount.group(1) or amount.group(2)).replace(",", ".")) if amount else None
    if value is not None:
        data = _load()
        data["costs"].append({"date": date.today().isoformat(), "kind": "fine", "amount": value})
        _save(data)
    return "\n".join(
        [
            f"Amount: {value:.2f} EUR" if value is not None else "Amount: not found",
            f"Deadline: {deadline.isoformat()}" if deadline else "Deadline: not found",
            f"Reference: {ref.group(1)}" if ref else "Reference: not found",
            f"Plate: {plate.group(1)}" if plate else "Plate: not found",
        ]
    )


def car_costs(months: int = 12) -> str:
    """Sum up what the car cost over the last months, by kind (fuel, fine, service, ...).

    Args:
        months: How many months back to count.
    """
    if months < 1:
        return "Months must be at least 1."
    since = date.today() - timedelta(days=round(months * 30.44))
    totals: dict[str, float] = {}
    for item in _load()["costs"]:
        when = _parse_date(str(item.get("date", "")))
        if when and when >= since:
            kind = str(item.get("kind", "other"))
            totals[kind] = totals.get(kind, 0.0) + float(item.get("amount", 0))
    if not totals:
        return f"No car costs in the last {months} months."
    lines = [f"{kind}: {amount:.2f}" for kind, amount in sorted(totals.items())]
    lines.append(f"total: {sum(totals.values()):.2f} over {months} months")
    return "\n".join(lines)


TOOLS = [log_fuel, service_due, parking_fine, car_costs]
RISK = {"log_fuel": "prepare", "parking_fine": "prepare"}  # the rest only read
