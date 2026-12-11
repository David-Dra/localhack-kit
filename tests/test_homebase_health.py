"""homebase health skill: medications, check-ups, health log, family events (all in a tmp sandbox)."""

import importlib.util
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def health(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_health", ROOT / "apps/homebase/skills/health.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    monkeypatch.setattr(mod, "_today", lambda: date(2026, 12, 11))
    return mod


def _mail(tmp_path, name, subject, body, sent="Mon, 01 Jun 2026 10:00:00 +0000"):
    (tmp_path / "mail").mkdir(exist_ok=True)
    (tmp_path / "mail" / name).write_text(f"From: a@example.com\nSubject: {subject}\nDate: {sent}\n\n{body}\n")


def test_module_shape(health):
    assert health.GROUP == "health"
    assert len(health.TOOLS) == 7
    for fn in health.TOOLS:
        assert fn.__doc__


def test_medication_schedule_and_ics(health, tmp_path):
    assert "08:00, 20:00" in health.add_medication("Amoxicillin", "500 mg", 2, "2026-12-18")
    sched = health.medication_schedule("2026-12-12")
    assert "08:00 Amoxicillin 500 mg" in sched and "20:00 Amoxicillin" in sched
    assert "no medications" in health.medication_schedule("2026-12-19")
    assert "2 daily reminders" in health.medication_ics()
    ics = (tmp_path / "outbox" / "medication.ics").read_text()
    assert ics.count("BEGIN:VEVENT") == 2 and ics.count("BEGIN:VALARM") == 2
    assert "RRULE:FREQ=DAILY;UNTIL=20261218T235959" in ics


def test_add_medication_rejects_bad_input(health):
    with pytest.raises(ValueError):
        health.add_medication("X", "1", 7, "2026-12-20")
    with pytest.raises(ValueError):
        health.add_medication("X", "1", 1, "2025-01-01")
    with pytest.raises(ValueError):
        health.medication_schedule("tomorrow-ish")


def test_appointments_due(health, tmp_path):
    _mail(tmp_path, "dent.eml", "Your dentist appointment", "Thanks for visiting on 2026-03-02.")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "car.txt").write_text("Car service done 15.11.2026 at the garage.")
    out = health.appointments_due()
    assert "dentist: last 2026-03-02" in out and "OVERDUE" in out
    assert "car service: last 2026-11-15" in out and "2027-11-15" in out
    assert "eye test: no past visit found" in out


def test_health_log_and_summary(health, tmp_path):
    health.add_medication("Ibuprofen", "200 mg", 3, "2026-12-20")
    health.health_log("headache in the morning")
    assert "1 log entries" in health.health_summary(7)
    md = (tmp_path / "out" / "health-summary.md").read_text()
    assert "headache in the morning" in md and "Ibuprofen 200 mg" in md and "no medical advice" in md


def test_family_events(health, tmp_path):
    _mail(tmp_path, "school.eml", "School nativity play", "The school play is on 2026-12-17 at 18:00.")
    _mail(tmp_path, "bday.eml", "Mia's birthday party", "Party on 2027-02-01!")
    _mail(tmp_path, "bill.eml", "Invoice", "Pay by 2026-12-15.")
    out = health.family_events(14)
    assert "2026-12-17 School nativity play" in out
    assert "birthday" not in out and "Invoice" not in out
    assert "no family events" in health.family_events(0) or "2026" not in health.family_events(0)
