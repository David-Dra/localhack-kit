"""Homebase calendar skill: iCalendar round trip, dates, free slots, booking writes files and never sends."""

import importlib.util
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from kit.capabilities.agent import tool_schema

PATH = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "calendar.py"


@pytest.fixture
def cal(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_skill_calendar", PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    return mod


def _next_weekday() -> date:
    d = date.today() + timedelta(days=7)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


SAMPLE = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:a1\r\n"
    "DTSTART;TZID=Europe/Berlin:{d}T090000\r\nDTEND:{d}T090000Z\r\n"
    "SUMMARY:Dentist\\, check-up with a very long title that needs to be folded across more than one line ok\r\n"
    "LOCATION:Main St 1\r\nATTENDEE;CN=Doc:mailto:doc@example.org\r\n"
    "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT1H\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_group_and_tools_have_schemas(cal):
    assert cal.GROUP == "calendar"
    names = {f.__name__ for f in cal.TOOLS}
    assert {"list_events", "find_free_slots", "book_appointment", "create_event", "reschedule_event"} <= names
    assert {"cancel_event", "add_reminder", "export_event_ics"} <= names
    for fn in cal.TOOLS:
        schema = tool_schema(fn)["function"]
        assert all(p.get("description") for p in schema["parameters"]["properties"].values()), fn.__name__


def test_parse_and_round_trip(cal):
    d = _next_weekday().strftime("%Y%m%d")
    [ev] = cal.parse_ics(SAMPLE.format(d=d))
    assert ev.summary.startswith("Dentist, check-up")
    assert ev.start.hour == 9 and ev.end.hour == 10  # 09:00Z is 10:00 Berlin in winter
    assert ev.attendees == ["doc@example.org"] and ev.alarms == [60]
    text = cal.dump_ics([ev])
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    [back] = cal.parse_ics(text)
    assert (back.summary, back.start, back.end, back.alarms, back.attendees) == (
        ev.summary,
        ev.start,
        ev.end,
        ev.alarms,
        ev.attendees,
    )


def test_relative_dates(cal):
    today = date(2026, 12, 11)  # a Friday
    assert cal._parse_day("today", today) == today
    assert cal._parse_day("tomorrow", today) == date(2026, 12, 12)
    assert cal._parse_day("next monday", today) == date(2026, 12, 14)
    assert cal._parse_day("next friday", today) == date(2026, 12, 18)
    assert cal.parse_when("2026-12-14T10:30").hour == 10
    assert cal.parse_when("tomorrow 14:00").hour == 14


def test_create_list_reschedule_cancel(cal, tmp_path):
    d = _next_weekday().isoformat()
    out = cal.create_event("Team sync", f"{d}T10:00", 30, location="Room 2")
    assert "created" in out and (tmp_path / "calendar.ics").is_file()
    assert "Team sync" in cal.list_events(d, d)
    assert "10:00-10:30" in cal.list_events(d, d)
    assert "11:00-11:30" in cal.reschedule_event("team sync", f"{d}T11:00")
    assert "reminder 10 min" in cal.add_reminder("Team", 10)
    assert "TRIGGER:-PT10M" in (tmp_path / "calendar.ics").read_text()
    exported = cal.export_event_ics("Team sync")
    assert exported.startswith("exported exports/") and list((tmp_path / "exports").glob("*.ics"))
    assert "cancelled" in cal.cancel_event("Team sync")
    assert "no events" in cal.list_events(d, d)
    with pytest.raises(ValueError):
        cal.cancel_event("nothing like this")


def test_free_slots_skip_busy_time(cal):
    d = _next_weekday().isoformat()
    cal.create_event("Busy", f"{d}T09:00", 60)
    slots = cal.find_free_slots(30, d, d, "09:00", "11:00").splitlines()
    assert slots[0].endswith("10:00-10:30") and len(slots) == 2


def test_book_appointment_writes_invite_and_draft(cal, tmp_path):
    d = _next_weekday().isoformat()
    cal.create_event("Busy", f"{d}T09:00", 60)
    out = cal.book_appointment("Coffee chat", "ana@example.org", 30, d, d, "09:00", "12:00", "Cafe")
    assert "booked" in out and "10:00-10:30" in out and "not sent" in out
    [invite] = (tmp_path / "outbox").glob("*.ics")
    text = invite.read_text()
    assert "METHOD:REQUEST" in text and "ATTENDEE;ROLE=REQ-PARTICIPANT;RSVP=TRUE:mailto:ana@example.org" in text
    [draft] = (tmp_path / "outbox" / "drafts").glob("*.eml")
    assert draft.read_text().startswith("To: ana@example.org")
    assert "Coffee chat" in cal.list_events(d, d)


def test_book_appointment_no_slot(cal):
    d = _next_weekday().isoformat()
    cal.create_event("All day", f"{d}T08:00", 600)
    assert "nothing booked" in cal.book_appointment("X", "a@b.c", 30, d, d)


def test_output_stays_in_sandbox(cal):
    with pytest.raises(ValueError):
        cal._out("outbox", "../../escape.ics")


def test_now_is_aware(cal):
    assert cal.parse_when("today").tzinfo is not None
    assert isinstance(cal.parse_when("today"), datetime)
