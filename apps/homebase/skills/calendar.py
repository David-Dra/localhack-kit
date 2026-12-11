"""calendar: read and change the local calendar (sandbox/calendar.ics). Tools never send: invites and drafts are
written to sandbox/outbox/ for the user to open.

find_free_slots and book_appointment follow the user's saved preferences (skills/prefs.py): appointment_hours when
the caller gives no earliest/latest, working_days (default Monday to Friday) and quiet_hours."""

from __future__ import annotations

import importlib.util
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

GROUP = "calendar"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"
TZ = ZoneInfo("Europe/Berlin")
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
HOURS = ("09:00", "17:00")  # when the caller gives no hours and there is no appointment_hours preference

_spec = importlib.util.spec_from_file_location("kit_homebase_prefs", Path(__file__).with_name("prefs.py"))
prefs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prefs)


# ---------- iCalendar ----------
@dataclass
class Event:
    uid: str
    summary: str
    start: datetime
    end: datetime
    location: str = ""
    description: str = ""
    attendees: list[str] = field(default_factory=list)
    alarms: list[int] = field(default_factory=list)  # minutes before


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _fold(line: str) -> str:
    out, cur = [], line
    while len(cur.encode()) > 75:
        cut = 75 if not out else 74
        while len(cur[:cut].encode()) > (75 if not out else 74):
            cut -= 1
        out.append(cur[:cut])
        cur = cur[cut:]
    out.append(cur)
    return "\r\n ".join(out)


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def _unesc(s: str) -> str:
    return s.replace(r"\n", "\n").replace(r"\N", "\n").replace(r"\,", ",").replace(r"\;", ";").replace("\\\\", "\\")


def _parse_dt(params: dict[str, str], value: str) -> datetime:
    if "T" not in value:
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=TZ)
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).astimezone(TZ)
    tz = ZoneInfo(params["TZID"]) if "TZID" in params else TZ
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=tz).astimezone(TZ)


def _split(line: str) -> tuple[str, dict[str, str], str]:
    head, _, value = line.partition(":")
    name, *params = head.split(";")
    pd = {}
    for p in params:
        k, _, v = p.partition("=")
        pd[k.upper()] = v.strip('"')
    return name.upper(), pd, value


def parse_ics(text: str) -> list[Event]:
    events, cur, in_alarm = [], None, False
    for line in _unfold(text):
        name, params, value = _split(line)
        if name == "BEGIN" and value == "VEVENT":
            cur = {"attendees": [], "alarms": []}
        elif name == "BEGIN" and value == "VALARM":
            in_alarm = True
        elif name == "END" and value == "VALARM":
            in_alarm = False
        elif name == "END" and value == "VEVENT" and cur is not None:
            start = cur.get("start") or datetime.now(TZ)
            events.append(
                Event(
                    uid=cur.get("uid") or uuid.uuid4().hex,
                    summary=cur.get("summary", ""),
                    start=start,
                    end=cur.get("end") or start + timedelta(hours=1),
                    location=cur.get("location", ""),
                    description=cur.get("description", ""),
                    attendees=cur["attendees"],
                    alarms=cur["alarms"],
                )
            )
            cur = None
        elif cur is None:
            continue
        elif in_alarm:
            if name == "TRIGGER":
                cur["alarms"].append(_trigger_minutes(value))
        elif name == "UID":
            cur["uid"] = value
        elif name in ("SUMMARY", "LOCATION", "DESCRIPTION"):
            cur[name.lower()] = _unesc(value)
        elif name == "DTSTART":
            cur["start"] = _parse_dt(params, value)
        elif name == "DTEND":
            cur["end"] = _parse_dt(params, value)
        elif name == "ATTENDEE":
            cur["attendees"].append(value.split(":", 1)[-1] if value.lower().startswith("mailto:") else value)
    return events


def _trigger_minutes(value: str) -> int:
    v = value.lstrip("-").removeprefix("P")
    days = hours = minutes = 0
    if "D" in v:
        d, v = v.split("D", 1)
        days = int(d or 0)
    v = v.removeprefix("T")
    if "H" in v:
        h, v = v.split("H", 1)
        hours = int(h or 0)
    if "M" in v:
        minutes = int(v.split("M", 1)[0] or 0)
    return days * 1440 + hours * 60 + minutes


def _fmt(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%Y%m%dT%H%M%S")


def _event_lines(e: Event, organizer: bool = False) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{e.uid}",
        f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART;TZID=Europe/Berlin:{_fmt(e.start)}",
        f"DTEND;TZID=Europe/Berlin:{_fmt(e.end)}",
        f"SUMMARY:{_esc(e.summary)}",
    ]
    if e.location:
        lines.append(f"LOCATION:{_esc(e.location)}")
    if e.description:
        lines.append(f"DESCRIPTION:{_esc(e.description)}")
    if organizer:
        lines.append("ORGANIZER:mailto:me@homebase.local")
    for a in e.attendees:
        lines.append(f"ATTENDEE;ROLE=REQ-PARTICIPANT;RSVP=TRUE:mailto:{a}")
    for m in e.alarms:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(e.summary)}", f"TRIGGER:-PT{m}M", "END:VALARM"]
    lines.append("END:VEVENT")
    return lines


def dump_ics(events: list[Event], method: str = "") -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//localhack-kit//homebase//EN", "CALSCALE:GREGORIAN"]
    if method:
        lines.append(f"METHOD:{method}")
    for e in events:
        lines += _event_lines(e, organizer=bool(method))
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


# ---------- storage ----------
def _cal_path() -> Path:
    return SANDBOX / "calendar.ics"


def _load() -> list[Event]:
    p = _cal_path()
    return parse_ics(p.read_text(encoding="utf-8")) if p.is_file() else []


def _save(events: list[Event]) -> None:
    p = _cal_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dump_ics(sorted(events, key=lambda e: e.start)), encoding="utf-8", newline="")


def _safe_name(text: str) -> str:
    keep = "".join(c if c.isalnum() or c in "-_" else "-" for c in text.lower()).strip("-")
    return (keep or "event")[:40]


def _out(sub: str, name: str) -> Path:
    base = (SANDBOX / sub).resolve()
    base.mkdir(parents=True, exist_ok=True)
    p = (base / name).resolve()
    if base not in p.parents:
        raise ValueError("path leaves the sandbox")
    return p


def _find(events: list[Event], ref: str) -> Event:
    ref_l = ref.strip().lower()
    for e in events:
        if e.uid.lower() == ref_l:
            return e
    hits = [e for e in events if ref_l and ref_l in e.summary.lower()]
    if not hits:
        raise ValueError(f"no event matches '{ref}'")
    now = datetime.now(TZ)
    upcoming = [e for e in hits if e.end >= now]
    return min(upcoming or hits, key=lambda e: e.start)


# ---------- dates ----------
def _parse_day(text: str, today: date | None = None) -> date:
    t = (text or "today").strip().lower()
    today = today or datetime.now(TZ).date()
    if t == "today":
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    words = t.split()
    if words and words[-1] in _DAYS:
        target = _DAYS.index(words[-1])
        ahead = (target - today.weekday()) % 7
        if words[0] == "next" or ahead == 0:
            ahead = ahead or 7
        return today + timedelta(days=ahead)
    return date.fromisoformat(t[:10])


def parse_when(text: str, default_time: str = "09:00") -> datetime:
    """ISO date/datetime, or 'today' / 'tomorrow' / 'next monday' with an optional 'HH:MM' at the end."""
    t = (text or "").strip()
    try:
        dt = datetime.fromisoformat(t)
        return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)
    except ValueError:
        pass
    parts = t.split()
    clock = default_time
    if parts and ":" in parts[-1]:
        clock = parts.pop()
    if parts and parts[-1] == "at":
        parts.pop()
    d = _parse_day(" ".join(parts) or "today")
    hh, mm = (int(x) for x in clock.split(":")[:2])
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ)


def _range(start: str, end: str) -> tuple[datetime, datetime]:
    s = parse_when(start or "today", "00:00")
    e = parse_when(end, "23:59") if end else s.replace(hour=23, minute=59) + timedelta(days=6)
    if e.hour == 0 and e.minute == 0 and "T" not in (end or "") and ":" not in (end or ""):
        e = e.replace(hour=23, minute=59)
    return s, e


def _show(e: Event) -> str:
    s = f"{e.start:%a %Y-%m-%d %H:%M}-{e.end:%H:%M} {e.summary} [uid {e.uid}]"
    if e.location:
        s += f" @ {e.location}"
    return s


@dataclass
class _Rules:
    """When a slot may be: hours of day, weekdays (Monday = 0), quiet windows in minutes of the day."""

    earliest: str
    latest: str
    days: set[int]
    quiet: list[tuple[int, int]]
    note: str  # which saved preferences were followed, for the answer ('' when none)


def _minutes(hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return h * 60 + m


def _rules(earliest: str = "", latest: str = "") -> _Rules:
    """The caller's hours, else the appointment_hours preference, else 09:00-17:00; plus working_days, quiet_hours."""
    saved = prefs.load(SANDBOX)
    used = []
    if not earliest or not latest:
        try:
            pref = prefs.hours(saved["appointment_hours"])
            used.append(f"appointment_hours {'-'.join(pref)}")
        except (KeyError, ValueError):
            pref = HOURS
        earliest, latest = earliest or pref[0], latest or pref[1]
    try:
        days = set(prefs.days(saved["working_days"]))
        used.append(f"working_days {saved['working_days']}")
    except (KeyError, ValueError):
        days = {0, 1, 2, 3, 4}
    quiet: list[tuple[int, int]] = []
    try:
        a, b = (_minutes(x) for x in prefs.hours(saved["quiet_hours"]))
        quiet = [(a, b)] if a < b else [(a, 24 * 60), (0, b)]  # 22:00-07:00 wraps over midnight
        used.append(f"quiet_hours {saved['quiet_hours']}")
    except (KeyError, ValueError):
        pass
    note = f"(following your preferences: {', '.join(used)})" if used else ""
    return _Rules(earliest, latest, days, quiet, note)


def _quiet(rules: _Rules, start: datetime, need: timedelta) -> bool:
    a = start.hour * 60 + start.minute
    b = a + int(need.total_seconds() // 60)
    return any(a < q2 and q1 < b for q1, q2 in rules.quiet)


def _free_slots(duration: int, s: datetime, e: datetime, rules: _Rules) -> list[datetime]:
    events = _load()
    eh, em = (int(x) for x in rules.earliest.split(":"))
    lh, lm = (int(x) for x in rules.latest.split(":"))
    step, need = timedelta(minutes=15), timedelta(minutes=duration)
    slots, day = [], s.date()
    now = datetime.now(TZ)
    while day <= e.date():
        if day.weekday() in rules.days:
            cur = datetime(day.year, day.month, day.day, eh, em, tzinfo=TZ)
            stop = datetime(day.year, day.month, day.day, lh, lm, tzinfo=TZ)
            cur = max(cur, s)
            if cur.minute % 15:
                cur += timedelta(minutes=15 - cur.minute % 15)
            cur = cur.replace(second=0, microsecond=0)
            while cur + need <= min(stop, e + timedelta(minutes=1)):
                busy = any(x.start < cur + need and cur < x.end for x in events)
                if cur >= now and not busy and not _quiet(rules, cur, need):
                    slots.append(cur)
                    cur += need
                else:
                    cur += step
        day += timedelta(days=1)
    return slots


# ---------- tools ----------
def list_events(start: str = "today", end: str = "") -> str:
    """List calendar events between two dates.

    Args:
        start: First day, ISO date or 'today', 'tomorrow', 'next monday'. Default today.
        end: Last day (inclusive). Default a week after start.
    """
    s, e = _range(start, end)
    hits = [x for x in sorted(_load(), key=lambda x: x.start) if x.end >= s and x.start <= e]
    if not hits:
        return f"no events between {s:%Y-%m-%d} and {e:%Y-%m-%d}"
    return "\n".join(_show(x) for x in hits)


def find_free_slots(
    duration_minutes: int = 30, start: str = "today", end: str = "", earliest: str = "", latest: str = ""
) -> str:
    """Find free time slots on working days (the user's saved hours and days when the caller gives none).

    Args:
        duration_minutes: Length of the slot in minutes.
        start: First day to search, ISO date or 'today', 'tomorrow', 'next monday'.
        end: Last day to search (inclusive). Default a week after start.
        earliest: Earliest start time of day, HH:MM; '' for the appointment_hours preference, else 09:00.
        latest: Latest end time of day, HH:MM; '' for the appointment_hours preference, else 17:00.
    """
    s, e = _range(start, end)
    rules = _rules(earliest, latest)
    slots = _free_slots(int(duration_minutes), s, e, rules)
    note = f"\n{rules.note}" if rules.note else ""
    if not slots:
        return "no free slot found" + (f" {rules.note}" if rules.note else "")
    d = timedelta(minutes=int(duration_minutes))
    return "\n".join(f"{x:%a %Y-%m-%d %H:%M}-{x + d:%H:%M}" for x in slots[:10]) + note


def create_event(
    title: str, start: str, duration_minutes: int = 60, location: str = "", description: str = "", attendees: str = ""
) -> str:
    """Add an event to the calendar.

    Args:
        title: Event title.
        start: Start, ISO datetime or 'tomorrow 14:00', 'next monday 10:00'.
        duration_minutes: Length in minutes.
        location: Where it happens.
        description: Notes.
        attendees: Comma-separated email addresses.
    """
    events = _load()
    st = parse_when(start)
    ev = Event(
        uid=f"{uuid.uuid4().hex[:12]}@homebase",
        summary=title,
        start=st,
        end=st + timedelta(minutes=int(duration_minutes)),
        location=location,
        description=description,
        attendees=[a.strip() for a in attendees.split(",") if a.strip()],
    )
    clash = [x for x in events if x.start < ev.end and ev.start < x.end]
    events.append(ev)
    _save(events)
    msg = f"created: {_show(ev)}"
    if clash:
        msg += f" (overlaps {', '.join(x.summary for x in clash)})"
    return msg


def book_appointment(
    title: str,
    with_email: str,
    duration_minutes: int = 30,
    start: str = "tomorrow",
    end: str = "",
    earliest: str = "",
    latest: str = "",
    location: str = "",
) -> str:
    """Book the first free slot with someone: adds it to the calendar and writes an invite and a draft email.

    Args:
        title: Appointment title.
        with_email: Email address of the other person.
        duration_minutes: Length in minutes.
        start: First day to search, ISO date or 'today', 'tomorrow', 'next monday'.
        end: Last day to search (inclusive). Default a week after start.
        earliest: Earliest start time of day, HH:MM; '' for the appointment_hours preference, else 09:00.
        latest: Latest end time of day, HH:MM; '' for the appointment_hours preference, else 17:00.
        location: Where it happens.
    """
    s, e = _range(start, end)
    rules = _rules(earliest, latest)
    note = f" {rules.note}" if rules.note else ""
    slots = _free_slots(int(duration_minutes), s, e, rules)
    if not slots:
        return "no free slot found, nothing booked" + note
    st = slots[0]
    events = _load()
    ev = Event(
        uid=f"{uuid.uuid4().hex[:12]}@homebase",
        summary=title,
        start=st,
        end=st + timedelta(minutes=int(duration_minutes)),
        location=location,
        attendees=[with_email.strip()],
    )
    events.append(ev)
    _save(events)
    stem = f"{st:%Y%m%d-%H%M}-{_safe_name(title)}"
    invite = _out("outbox", f"{stem}.ics")
    invite.write_text(dump_ics([ev], method="REQUEST"), encoding="utf-8", newline="")
    draft = _out("outbox/drafts", f"{stem}.eml")
    when = f"{st:%A, %d %B %Y, %H:%M}-{ev.end:%H:%M}"
    body = f"Hi,\n\nI booked {title} for {when}" + (f" at {location}" if location else "") + ".\n"
    body += "The invite is attached. Let me know if that time does not work.\n\nBest regards\n"
    draft.write_text(
        f"To: {with_email}\nSubject: {title}: {st:%d.%m.%Y %H:%M}\nX-Homebase-Attachment: {invite.name}\n"
        f"Content-Type: text/plain; charset=utf-8\n\n{body}",
        encoding="utf-8",
    )
    rel = lambda p: p.relative_to(SANDBOX.resolve()).as_posix()  # noqa: E731
    return f"booked: {_show(ev)}; invite {rel(invite)}; draft {rel(draft)} (not sent){note}"


def reschedule_event(event: str, new_start: str) -> str:
    """Move an event to a new start time, keeping its length.

    Args:
        event: Event uid or (part of) its title.
        new_start: New start, ISO datetime or 'tomorrow 14:00'.
    """
    events = _load()
    ev = _find(events, event)
    length = ev.end - ev.start
    ev.start = parse_when(new_start)
    ev.end = ev.start + length
    _save(events)
    return f"moved: {_show(ev)}"


def cancel_event(event: str) -> str:
    """Remove an event from the calendar.

    Args:
        event: Event uid or (part of) its title.
    """
    events = _load()
    ev = _find(events, event)
    events = [x for x in events if x.uid != ev.uid]
    _save(events)
    return f"cancelled: {_show(ev)}"


def add_reminder(event: str, minutes_before: int = 15) -> str:
    """Add a reminder (alarm) to an event.

    Args:
        event: Event uid or (part of) its title.
        minutes_before: How many minutes before the start to remind.
    """
    events = _load()
    ev = _find(events, event)
    m = int(minutes_before)
    if m not in ev.alarms:
        ev.alarms.append(m)
    _save(events)
    return f"reminder {m} min before: {_show(ev)}"


def export_event_ics(event: str) -> str:
    """Write one event as its own .ics file the user can open.

    Args:
        event: Event uid or (part of) its title.
    """
    ev = _find(_load(), event)
    p = _out("exports", f"{ev.start:%Y%m%d-%H%M}-{_safe_name(ev.summary)}.ics")
    p.write_text(dump_ics([ev], method="PUBLISH"), encoding="utf-8", newline="")
    return f"exported {p.relative_to(SANDBOX.resolve()).as_posix()}"


TOOLS = [
    list_events,
    find_free_slots,
    book_appointment,
    create_event,
    reschedule_event,
    cancel_event,
    add_reminder,
    export_event_ics,
]
RISK = {
    "book_appointment": "prepare",
    "create_event": "prepare",
    "reschedule_event": "prepare",
    "add_reminder": "prepare",
    "export_event_ics": "prepare",
    "cancel_event": "act",  # removes the event for good: the user approves it first
}
