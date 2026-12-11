"""health skill: medication reminders, check-up due dates, a health log and family events.

Organising only: these tools store, schedule and summarise what the user wrote down. They never give medical advice.
Data lives in the app sandbox: health.json, mail/*.eml, docs/, outbox/medication.ics, out/health-summary.md.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path

GROUP = "health"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

# Check-up kind -> (keywords that mark a past visit, months until the next one)
CHECKUPS = {
    "dentist": (("dentist", "dental"), 6),
    "eye test": (("eye test", "optician", "eye exam"), 24),
    "car service": (("car service", "inspection", "mot"), 12),
    "vaccination": (("vaccination", "vaccine", "booster"), 12),
}
FAMILY_WORDS = ("school", "birthday", "party", "parents' evening", "parent evening", "trip", "play", "sports day")
DOSE_HOURS = {1: [8], 2: [8, 20], 3: [8, 14, 20], 4: [8, 12, 16, 20]}
DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b|\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b")
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
WRITTEN_DATE_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\.?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+(\d{4}))?\b",
    re.I,
)


def _today() -> date:
    return date.today()


def _parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise ValueError(f"'{text}' is not a date; use YYYY-MM-DD") from None


def _data_path() -> Path:
    return SANDBOX / "health.json"


def _load() -> dict:
    path = _data_path()
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data.setdefault("medications", [])
    data.setdefault("log", [])
    return data


def _save(data: dict) -> None:
    SANDBOX.mkdir(parents=True, exist_ok=True)
    _data_path().write_text(json.dumps(data, indent=2), encoding="utf-8")


def _dates_in(text: str) -> list[date]:
    found = []
    for m in DATE_RE.finditer(text):
        try:
            if m.group(1):
                found.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            else:
                found.append(date(int(m.group(6)), int(m.group(5)), int(m.group(4))))
        except ValueError:
            continue
    for m in WRITTEN_DATE_RE.finditer(text):  # "17 December", "Sat 19 Dec 2026"
        month = MONTHS[m.group(2)[:3].lower()]
        year = int(m.group(3)) if m.group(3) else _today().year
        try:
            d = date(year, month, int(m.group(1)))
        except ValueError:
            continue
        if not m.group(3) and d < _today() - timedelta(days=180):
            d = d.replace(year=year + 1)
        found.append(d)
    return found


def _sources() -> list[tuple[str, str, date | None]]:
    """(name, text, sent date) for every mail and text doc in the sandbox."""
    out = []
    for path in sorted((SANDBOX / "mail").glob("*.eml")):
        msg = BytesParser(policy=policy.default).parse(path.open("rb"))
        body = msg.get_body(preferencelist=("plain",))
        text = f"{msg.get('subject', '')}\n{body.get_content() if body else ''}"
        sent = None
        try:
            sent = msg["date"].datetime.date() if msg["date"] else None
        except (AttributeError, TypeError, ValueError):
            sent = None
        out.append((f"mail/{path.name}", text, sent))
    docs = SANDBOX / "docs"
    if docs.is_dir():
        for path in sorted(docs.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".txt", ".md"}:
                out.append((f"docs/{path.name}", path.read_text(encoding="utf-8", errors="replace"), None))
    return out


def _active(med: dict, day: date) -> bool:
    return date.fromisoformat(med["start"]) <= day <= date.fromisoformat(med["until"])


def add_medication(name: str, dose: str, times_per_day: int, until: str) -> str:
    """Add a medication the user takes, so it shows up in the daily schedule and reminders.

    Args:
        name: Medication name as written on the pack, e.g. "Amoxicillin".
        dose: Dose per intake as the user was told, e.g. "500 mg".
        times_per_day: How many times a day it is taken (1 to 4).
        until: Last day to take it, YYYY-MM-DD.
    """
    if not name.strip():
        raise ValueError("name is empty")
    if times_per_day not in DOSE_HOURS:
        raise ValueError("times_per_day must be 1, 2, 3 or 4")
    end = _parse_date(until)
    start = _today()
    if end < start:
        raise ValueError(f"until ({until}) is in the past")
    data = _load()
    data["medications"].append(
        {
            "name": name.strip(),
            "dose": dose.strip(),
            "times_per_day": times_per_day,
            "start": start.isoformat(),
            "until": end.isoformat(),
        }
    )
    _save(data)
    hours = ", ".join(f"{h:02d}:00" for h in DOSE_HOURS[times_per_day])
    return f"added {name.strip()} {dose.strip()} at {hours} until {end.isoformat()}"


def medication_schedule(day: str) -> str:
    """List which medications to take on a day and at what times.

    Args:
        day: The day, YYYY-MM-DD, or "today".
    """
    when = _today() if day.strip().lower() == "today" else _parse_date(day)
    rows = []
    for med in _load()["medications"]:
        if _active(med, when):
            for h in DOSE_HOURS[med["times_per_day"]]:
                rows.append((h, f"{h:02d}:00 {med['name']} {med['dose']}"))
    if not rows:
        return f"no medications on {when.isoformat()}"
    return f"{when.isoformat()}:\n" + "\n".join(r for _, r in sorted(rows))


def medication_ics() -> str:
    """Write daily calendar reminders (with alarms) for every medication to outbox/medication.ics."""
    meds = _load()["medications"]
    if not meds:
        return "no medications saved; add one with add_medication first"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//localhack-kit//homebase health//EN"]
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    count = 0
    for i, med in enumerate(meds):
        start, end = date.fromisoformat(med["start"]), date.fromisoformat(med["until"])
        for h in DOSE_HOURS[med["times_per_day"]]:
            count += 1
            lines += [
                "BEGIN:VEVENT",
                f"UID:med-{i}-{h}@homebase",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{start.strftime('%Y%m%d')}T{h:02d}0000",
                "DURATION:PT10M",
                f"RRULE:FREQ=DAILY;UNTIL={end.strftime('%Y%m%d')}T235959",
                f"SUMMARY:{med['name']} {med['dose']}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:Take {med['name']} {med['dose']}",
                "TRIGGER:PT0M",
                "END:VALARM",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    out = SANDBOX / "outbox" / "medication.ics"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return f"wrote {count} daily reminders to outbox/medication.ics"


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


def appointments_due() -> str:
    """Check when check-ups are due (dentist, eye test, car service, vaccination) from the last visit in mail/docs."""
    last: dict[str, tuple[date, str]] = {}
    for name, text, sent in _sources():
        low = text.lower()
        visit = re.search(
            r"(?:your last (?:check-up|checkup|visit|service|inspection) was|thanks? (?:you )?for (?:your )?visit\w*|"
            r"(?:service|check-up|checkup|inspection|vaccination|eye test) (?:done|completed|carried out)|"
            r"last service|invoice for (?:your )?(?:treatment|service)|treatment invoice)[^\n]*",
            text,
            re.I,
        )
        if not visit:  # offers, reminders, booking slots are not a past visit
            continue
        for kind, (words, _) in CHECKUPS.items():
            if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
                phrase = visit.group(0)
                dates = [d for d in _dates_in(phrase) if d <= _today()]
                ym = re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{4})", phrase, re.I)
                if not dates and ym:  # "your last check-up was in December 2025"
                    dates = [date(int(ym.group(2)), MONTHS[ym.group(1).lower()], 1)]
                if not phrase.lower().startswith(("your last", "last service")):
                    dates = dates or [d for d in _dates_in(text) if d <= _today()] or ([sent] if sent else [])
                if dates:
                    seen = max(dates)
                    if kind not in last or seen > last[kind][0]:
                        last[kind] = (seen, name)
    today = _today()
    lines = []
    for kind, (_, months) in CHECKUPS.items():
        if kind not in last:
            lines.append(f"{kind}: no past visit found")
            continue
        seen, src = last[kind]
        due = _add_months(seen, months)
        state = "OVERDUE" if due < today else ("due soon" if due <= today + timedelta(days=30) else "ok")
        lines.append(f"{kind}: last {seen.isoformat()} ({src}), next due {due.isoformat()} - {state}")
    return "\n".join(lines)


def health_log(entry: str) -> str:
    """Add a dated note to the health log (symptoms, how the user feels, what a doctor said).

    Args:
        entry: The note in the user's own words.
    """
    if not entry.strip():
        raise ValueError("entry is empty")
    data = _load()
    data["log"].append({"date": _today().isoformat(), "entry": entry.strip()})
    _save(data)
    return f"logged for {_today().isoformat()}"


def health_summary(days: int) -> str:
    """Write a markdown summary of the last days of the health log and current medications, to take to a doctor visit.

    Args:
        days: How many days back to include.
    """
    if days < 1:
        raise ValueError("days must be at least 1")
    data = _load()
    since = _today() - timedelta(days=days)
    notes = [e for e in data["log"] if date.fromisoformat(e["date"]) >= since]
    meds = [m for m in data["medications"] if _active(m, _today())]
    md = [
        f"# Health notes, {since.isoformat()} to {_today().isoformat()}",
        "",
        "_Written by the user for a doctor visit. Notes only, no medical advice._",
        "",
        "## Medications",
    ]
    md += [f"- {m['name']} {m['dose']}, {m['times_per_day']}x a day, until {m['until']}" for m in meds] or ["- none"]
    md += ["", "## Log"]
    md += [f"- {e['date']}: {e['entry']}" for e in notes] or ["- no entries"]
    out = SANDBOX / "out" / "health-summary.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    return f"wrote out/health-summary.md ({len(notes)} log entries, {len(meds)} medications)"


def family_events(days: int) -> str:
    """Find upcoming family events in mail (school events, birthdays, parties) in the next days.

    Args:
        days: How many days ahead to look.
    """
    today = _today()
    end = today + timedelta(days=days)
    found = set()
    for name, text, _ in _sources():
        if not name.startswith("mail/"):
            continue
        low = text.lower()
        if not any(w in low for w in FAMILY_WORDS):
            continue
        subject = text.splitlines()[0].strip() if text else name
        # one entry per event: the latest date in range is the event, earlier ones are reply-by dates
        dates = [d for d in _dates_in(text) if today <= d <= end]
        if dates:
            found.add((max(dates), subject, name))
    if not found:
        return f"no family events in the next {days} days"
    return "\n".join(f"{d.isoformat()} {subj} ({src})" for d, subj, src in sorted(found))


TOOLS = [
    add_medication,
    medication_schedule,
    medication_ics,
    appointments_due,
    health_log,
    health_summary,
    family_events,
]
RISK = {"add_medication": "prepare", "medication_ics": "prepare", "health_log": "prepare", "health_summary": "prepare"}
