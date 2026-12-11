"""travel skill: find booking emails, pull out the details, build an itinerary, put trips in the calendar.

Emails are sandbox/mail/<id>.eml. Booking bodies are read with simple "Label: value" lines
(Booking reference, From, To, Departure, Arrival, Check-in, Check-out, Address, Pick-up, Drop-off).
Times look like "2026-12-20 08:15 Europe/Berlin"; the zone is optional (UTC is assumed).
"""

from __future__ import annotations

import email
import re
from datetime import datetime, timedelta
from email import policy
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

GROUP = "travel"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

_KINDS = [
    ("flight", ("flight", "airline", "boarding", "gate", " air ", "seat ", "baggage")),
    ("train", ("train", "rail", "coach", "platform")),
    ("hotel", ("hotel", "room", "check-in date", "stay")),
    ("car-rental", ("car rental", "rental car", "pick-up", "pickup")),
]
_LABELS = {
    "ref": r"(?:booking reference|booking ref|confirmation(?: number| code)?|pnr)",
    "from": r"(?:from|origin)",
    "to": r"(?:to|destination)",
    "departure": r"(?:departure|departs|depart)",
    "arrival": r"(?:arrival|arrives|arrive)",
    "check_in": r"(?:check-in|check in)",
    "check_out": r"(?:check-out|check out)",
    "address": r"(?:address|location)",
    "pick_up": r"(?:pick-up|pickup)",
    "drop_off": r"(?:drop-off|dropoff|return)",
    "trip": r"(?:trip)",
}
_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?(?:\s+([A-Za-z_]+/[A-Za-z_/]+|UTC))?")


def _mail_dir() -> Path:
    return SANDBOX / "mail"


def _load(email_id: str) -> tuple[str, str]:
    name = Path(email_id).name.removesuffix(".eml")
    path = _mail_dir() / f"{name}.eml"
    if not path.is_file():
        raise ValueError(f"no email '{email_id}' in mail/ (use find_bookings to list ids)")
    msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    part = msg.get_body(preferencelist=("plain",)) if msg.is_multipart() else msg
    body = part.get_content() if part is not None else ""
    return str(msg.get("Subject", "")), body


def _kind(text: str) -> str | None:
    low = text.lower()
    if not re.search(r"confirm|booking|reservation|itinerary|ticket", low):
        return None
    for kind, words in _KINDS:
        if any(w in low for w in words):
            return kind
    return None


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f"unknown time zone '{name}' (use an IANA name like Europe/Berlin)") from e


def _parse_time(value: str) -> datetime | None:
    m = _TIME.search(value or "")
    if not m:
        return None
    day, hm, zone = m.groups()
    dt = datetime.fromisoformat(f"{day} {hm or '00:00'}")
    return dt.replace(tzinfo=_zone(zone or "UTC"))


def _fields(email_id: str) -> dict:
    subject, body = _load(email_id)
    info: dict = {"id": Path(email_id).name.removesuffix(".eml"), "subject": subject}
    info["type"] = _kind(subject + "\n" + body) or "unknown"
    for key, label in _LABELS.items():
        m = re.search(rf"^\s*{label}\s*:\s*(.+)$", body, re.I | re.M)
        if m:
            info[key] = m.group(1).strip()
    if "ref" not in info:  # mid-sentence: "your booking is confirmed. Booking reference: QX7P2L"
        m = re.search(rf"{_LABELS['ref']}\s*:?\s*([A-Z0-9][A-Z0-9-]{{3,}})\b", subject + "\n" + body, re.I)
        if m:
            info["ref"] = m.group(1)
    return info


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M %Z")


def find_bookings() -> str:
    """List flight, train, hotel and car-rental confirmation emails in the inbox.

    Returns:
        One line per booking: email id, type and subject.
    """
    if not _mail_dir().is_dir():
        return "no mail folder"
    lines = []
    for path in sorted(_mail_dir().glob("*.eml")):
        subject, body = _load(path.stem)
        kind = _kind(subject + "\n" + body)
        if kind:
            lines.append(f"{path.stem} | {kind} | {subject}")
    return "\n".join(lines) or "no booking emails found"


def extract_booking(email_id: str) -> str:
    """Read one booking email and pull out its travel details.

    Args:
        email_id: The email id from find_bookings (the file name without .eml).

    Returns:
        Type, booking reference, from/to, departure/arrival with time zones, hotel check-in/out and address.
    """
    info = _fields(email_id)
    out = [f"type: {info['type']}"]
    for key in ("ref", "from", "to", "departure", "arrival", "check_in", "check_out", "pick_up", "drop_off", "address"):
        if key in info:
            value = info[key]
            if key in ("departure", "arrival", "check_in", "check_out", "pick_up", "drop_off"):
                dt = _parse_time(value)
                value = _fmt(dt) if dt else value
            out.append(f"{key.replace('_', '-')}: {value}")
    return "\n".join(out)


def _events(info: dict) -> list[dict]:
    """Calendar events for one booking: summary, start, end, location, reminder minutes before start."""
    kind, ref = info["type"], info.get("ref", "")
    where = info.get("address") or info.get("from", "")
    evs = []
    if kind in ("flight", "train"):
        start = _parse_time(info.get("departure", ""))
        if start:
            end = _parse_time(info.get("arrival", "")) or start + timedelta(hours=2)
            title = f"{kind.title()} {info.get('from', '?')} -> {info.get('to', '?')} ({ref})".replace(" ()", "")
            alarm = 24 * 60 if kind == "flight" else 60
            evs.append({"summary": title, "start": start, "end": end, "location": where, "alarm": alarm})
    elif kind == "hotel":
        start = _parse_time(info.get("check_in", ""))
        end = _parse_time(info.get("check_out", ""))
        if start:
            evs.append(
                {
                    "summary": f"Hotel stay ({ref})".replace(" ()", ""),
                    "start": start,
                    "end": end or start + timedelta(days=1),
                    "location": where,
                    "alarm": 3 * 60,
                }
            )
    elif kind == "car-rental":
        start = _parse_time(info.get("pick_up", ""))
        if start:
            end = _parse_time(info.get("drop_off", "")) or start + timedelta(hours=1)
            evs.append({"summary": f"Car rental ({ref})".replace(" ()", ""), "start": start, "end": end,
                        "location": where, "alarm": 60})  # fmt: skip
    return evs


def _vevent(ev: dict, uid: str) -> str:
    def utc(dt: datetime) -> str:
        return dt.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    label = "Check in for your flight" if ev["alarm"] == 24 * 60 else f"Reminder: {ev['summary']}"
    return "\r\n".join(
        [
            "BEGIN:VEVENT",
            f"UID:{uid}@homebase",
            f"DTSTAMP:{utc(datetime.now(ZoneInfo('UTC')))}",
            f"DTSTART:{utc(ev['start'])}",
            f"DTEND:{utc(ev['end'])}",
            f"SUMMARY:{esc(ev['summary'])}",
            f"LOCATION:{esc(ev['location'])}",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{esc(label)}",
            f"TRIGGER:-PT{ev['alarm']}M",
            "END:VALARM",
            "END:VEVENT",
        ]
    )


def _append_calendar(vevents: list[str]) -> None:
    cal = SANDBOX / "calendar.ics"
    text = cal.read_text(encoding="utf-8") if cal.is_file() else ""
    if "END:VCALENDAR" not in text:
        text = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//homebase//travel//EN\r\nEND:VCALENDAR\r\n"
    head, _, tail = text.rpartition("END:VCALENDAR")
    cal.parent.mkdir(parents=True, exist_ok=True)
    cal.write_text(head + "\r\n".join(vevents) + "\r\nEND:VCALENDAR" + tail, encoding="utf-8")


def add_trip_to_calendar(email_id: str) -> str:
    """Add a booking to the calendar with reminders (a flight gets a check-in reminder 24 h before).

    Args:
        email_id: The booking email id from find_bookings.

    Returns:
        What was added, and the path of a standalone .ics file to share.
    """
    info = _fields(email_id)
    evs = _events(info)
    if not evs:
        return f"no dated {info['type']} booking found in {info['id']}; nothing added"
    vevents = [_vevent(ev, f"{info['id']}-{i}") for i, ev in enumerate(evs)]
    _append_calendar(vevents)
    outbox = SANDBOX / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    ics = outbox / f"{info['id']}.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//homebase//travel//EN\r\n" + "\r\n".join(vevents)
        + "\r\nEND:VCALENDAR\r\n", encoding="utf-8")  # fmt: skip
    names = ", ".join(f"{ev['summary']} at {_fmt(ev['start'])}" for ev in evs)
    return f"added {len(evs)} event(s) to calendar.ics: {names}; file: outbox/{ics.name}"


def itinerary(trip: str) -> str:
    """Write a day-by-day markdown itinerary from the booking emails.

    Args:
        trip: A trip name or destination to match in the emails, or a date range "YYYY-MM-DD..YYYY-MM-DD".

    Returns:
        The path of the markdown file in out/ and how many bookings it covers.
    """
    rng = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})\s*\.\.\s*(\d{4}-\d{2}-\d{2})\s*", trip)
    items: list[tuple[datetime, str]] = []
    for path in sorted(_mail_dir().glob("*.eml")) if _mail_dir().is_dir() else []:
        info = _fields(path.stem)
        if info["type"] == "unknown":
            continue
        evs = _events(info)
        if rng:
            lo, hi = rng.groups()
            evs = [e for e in evs if lo <= e["start"].strftime("%Y-%m-%d") <= hi]
        elif trip.lower() not in " ".join(str(v) for v in info.values()).lower():
            continue
        for ev in evs:
            line = f"- {ev['start'].strftime('%H:%M %Z')} {ev['summary']}"
            if ev["location"]:
                line += f" ({ev['location']})"
            items.append((ev["start"], line))
            if info["type"] == "hotel":
                items.append((ev["end"], f"- {ev['end'].strftime('%H:%M %Z')} Hotel check-out"))
    if not items:
        return f"no bookings match '{trip}'"
    items.sort(key=lambda x: x[0])
    md, day = [f"# Itinerary: {trip.strip()}", ""], None
    for dt, line in items:
        d = dt.strftime("%A %Y-%m-%d")
        if d != day:
            md += ["", f"## {d}"] if day else [f"## {d}"]
            day = d
        md.append(line)
    out = SANDBOX / "out"
    out.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", trip.lower()).strip("-") or "trip"
    path = out / f"itinerary-{slug}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return f"wrote out/{path.name} ({len(items)} entries)"


def local_time(time: str, from_zone: str, to_zone: str) -> str:
    """Convert a time from one time zone to another.

    Args:
        time: The time, "YYYY-MM-DD HH:MM" or just "HH:MM" (today).
        from_zone: IANA zone of the given time, e.g. Europe/Berlin.
        to_zone: IANA zone to convert to, e.g. America/New_York.

    Returns:
        The converted time with its zone.
    """
    src, dst = _zone(from_zone), _zone(to_zone)
    t = time.strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", t):
        t = f"{datetime.now(src).strftime('%Y-%m-%d')} {t}"
    try:
        dt = datetime.fromisoformat(t).replace(tzinfo=src)
    except ValueError as e:
        raise ValueError(f"can't read time '{time}'; use 'YYYY-MM-DD HH:MM' or 'HH:MM'") from e
    return f"{_fmt(dt)} = {_fmt(dt.astimezone(dst))} ({to_zone})"


def packing_list(destination: str, nights: int, kind: str = "leisure") -> str:
    """Make a simple packing list for a trip.

    Args:
        destination: Where you are going (words like beach, ski, snow, city change the list).
        nights: How many nights.
        kind: Trip kind: leisure, business, beach, ski or hiking.

    Returns:
        A markdown checklist.
    """
    if nights < 0:
        raise ValueError("nights must be 0 or more")
    n = max(1, nights)
    clothes = min(n + 1, 7)
    items = [
        "passport / ID",
        "tickets and booking confirmations",
        "phone + charger",
        "travel adapter",
        "toiletries",
        "medication",
        f"{clothes}x underwear",
        f"{clothes}x socks",
        f"{min(n, 5)}x shirts",
    ]
    if nights >= 1:
        items.append("sleepwear")
    words = f"{destination} {kind}".lower()
    if "business" in words:
        items += ["laptop + charger", "business outfit", "business cards"]
    if any(w in words for w in ("beach", "island", "summer")):
        items += ["swimwear", "sunscreen", "sunglasses", "sandals"]
    if any(w in words for w in ("ski", "snow", "winter", "alps")):
        items += ["warm jacket", "thermal layers", "gloves", "hat"]
    if any(w in words for w in ("hiking", "trek", "mountain")):
        items += ["hiking boots", "rain jacket", "water bottle", "first-aid kit"]
    if nights >= 7:
        items.append("laundry bag")
    return f"# Packing: {destination} ({nights} nights, {kind})\n" + "\n".join(f"- [ ] {i}" for i in items)


TOOLS = [find_bookings, extract_booking, itinerary, add_trip_to_calendar, local_time, packing_list]
RISK = {"itinerary": "prepare", "add_trip_to_calendar": "prepare"}
