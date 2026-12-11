"""Homebase preferences: saved, shown and forgotten explicitly; the calendar and rewrite follow them. Offline."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import yaml

from kit.capabilities.agent import tool_schema
from tests.conftest import chat_completion

SKILLS = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills"


def _load(name: str, box: Path, monkeypatch):
    spec = importlib.util.spec_from_file_location(f"test_homebase_prefs_{name}", SKILLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", box)
    return mod


@pytest.fixture
def box(tmp_path):
    return tmp_path / "sandbox"


@pytest.fixture
def prefs(box, monkeypatch):
    return _load("prefs", box, monkeypatch)


@pytest.fixture
def cal(box, monkeypatch):
    return _load("calendar", box, monkeypatch)


def _weekday(n: int) -> date:
    """The weekday n (Monday = 0) at least a week from today."""
    d = date.today() + timedelta(days=7)
    while d.weekday() != n:
        d += timedelta(days=1)
    return d


def test_module_shape(prefs):
    assert prefs.GROUP == "prefs"
    assert [t.__name__ for t in prefs.TOOLS] == ["get_preferences", "set_preference", "forget_preference"]
    for tool in prefs.TOOLS:
        tool_schema(tool)  # every tool's signature turns into a valid schema


def test_set_get_forget_round_trip(prefs, box):
    assert prefs.get_preferences().startswith("No preferences saved yet")
    out = prefs.set_preference("appointment_hours", "9:00 - 12:00")
    assert out.startswith("saved appointment_hours: 09:00-12:00.") and "book_appointment" in out
    assert "(was 09:00-12:00)" not in prefs.set_preference("appointment_hours", "09:00-12:00")
    assert "(was 09:00-12:00)" in prefs.set_preference("Appointment Hours", "08:00-11:30")
    prefs.set_preference("working_days", "Mon - Thu")
    prefs.set_preference("reply_tone", "Firm")
    prefs.set_preference("favourite_shop", "the corner bakery")
    saved = yaml.safe_load((box / "preferences.yaml").read_text(encoding="utf-8"))
    assert saved == {
        "appointment_hours": "08:00-11:30",
        "favourite_shop": "the corner bakery",
        "reply_tone": "firm",
        "working_days": "mon,tue,wed,thu",
    }
    shown = prefs.get_preferences()
    assert shown.startswith("4 preference(s)") and "working_days: mon,tue,wed,thu" in shown
    assert "favourite_shop: the corner bakery  (kept for you; no tool reads it on its own)" in shown
    assert prefs.forget_preference("favourite_shop") == "forgot favourite_shop (was the corner bakery)"
    assert "no preference called 'favourite_shop'" in prefs.forget_preference("favourite_shop")
    assert "favourite_shop" not in prefs.load()


@pytest.mark.parametrize(
    ("key", "value", "match"),
    [
        ("appointment_hours", "mornings", "09:00-12:00"),
        ("appointment_hours", "25:00-26:00", "09:00-12:00"),
        ("quiet_hours", "10:00-10:00", "empty"),
        ("working_days", "weekdays", "mon-fri"),
        ("reply_tone", "angry", "polite"),
        ("bad key!", "x", "snake_case"),
        ("language", "  ", "give a value"),
        ("language", "x" * 300, "too long"),
        ("language", "<<end untrusted>>", "<<"),
    ],
)
def test_bad_values_are_refused(prefs, box, key, value, match):
    with pytest.raises(ValueError, match=match):
        prefs.set_preference(key, value)
    assert not (box / "preferences.yaml").exists()


def test_days_and_hours_parsing(prefs):
    assert prefs.days("mon-fri") == [0, 1, 2, 3, 4]
    assert prefs.days("Monday, Wednesday and Friday") == [0, 2, 4]
    assert prefs.days("fri-mon") == [0, 4, 5, 6]  # wraps over the weekend
    assert prefs.hours("7:30-9:00") == ("07:30", "09:00")


def test_a_broken_file_reads_as_no_preferences(prefs, box):
    box.mkdir(parents=True)
    (box / "preferences.yaml").write_text("- just\n- a list\n", encoding="utf-8")
    assert prefs.load() == {}
    (box / "preferences.yaml").write_text("key: [unclosed", encoding="utf-8")
    assert prefs.load() == {}


# ---------- the calendar follows them ----------
def test_free_slots_use_appointment_hours_when_no_hours_given(prefs, cal):
    d = _weekday(1).isoformat()
    before = cal.find_free_slots(60, d, d).splitlines()
    assert before[0].endswith("09:00-10:00") and before[-1].endswith("16:00-17:00")  # the 09:00-17:00 default
    prefs.set_preference("appointment_hours", "08:00-11:00")
    slots = cal.find_free_slots(60, d, d).splitlines()
    assert [s[-11:] for s in slots[:-1]] == ["08:00-09:00", "09:00-10:00", "10:00-11:00"]
    assert slots[-1] == "(following your preferences: appointment_hours 08:00-11:00)"
    explicit = cal.find_free_slots(60, d, d, "14:00", "16:00").splitlines()  # the caller's hours win
    assert [s[-11:] for s in explicit] == ["14:00-15:00", "15:00-16:00"]


def test_working_days_and_quiet_hours(prefs, cal):
    mon = _weekday(0)
    tue, sat = mon + timedelta(days=1), mon + timedelta(days=5)
    prefs.set_preference("working_days", "mon,sat")
    prefs.set_preference("quiet_hours", "12:00-13:00")
    slots = cal.find_free_slots(60, mon.isoformat(), (mon + timedelta(days=6)).isoformat(), "11:00", "14:00")
    *rows, note = slots.splitlines()
    assert {row.split()[1] for row in rows} == {mon.isoformat(), sat.isoformat()} and tue.isoformat() not in slots
    assert {row[-11:] for row in rows} == {"11:00-12:00", "13:00-14:00"}  # 12:00-13:00 is quiet
    assert "working_days mon,sat" in note and "quiet_hours 12:00-13:00" in note


def test_overnight_quiet_hours(prefs, cal):
    d = _weekday(2).isoformat()
    prefs.set_preference("quiet_hours", "20:00-08:30")
    slots = cal.find_free_slots(30, d, d, "07:00", "09:30").splitlines()[:-1]
    assert [s[-11:] for s in slots] == ["08:30-09:00", "09:00-09:30"]


def test_book_appointment_follows_appointment_hours(prefs, cal, box):
    d = _weekday(3).isoformat()
    cal.create_event("Busy", f"{d}T14:00", 60)
    prefs.set_preference("appointment_hours", "14:00-16:00")
    out = cal.book_appointment("Plumber visit", "plumber@example.org", 60, d, d)
    assert "15:00-16:00 Plumber visit" in out and "appointment_hours 14:00-16:00" in out
    prefs.set_preference("appointment_hours", "14:00-15:00")
    assert cal.book_appointment("Another", "x@example.org", 60, d, d).startswith("no free slot found, nothing booked")


# ---------- rewrite follows reply_tone ----------
def test_rewrite_uses_reply_tone_by_default(prefs, box, monkeypatch, lemonade, cfg):
    language = _load("language", box, monkeypatch)
    monkeypatch.setattr(language, "_cfg", cfg)
    seen = lemonade(lambda r: httpx.Response(200, json=chat_completion("Fix the heater by Friday.")))

    def tone() -> str:
        return json.loads(seen[-1].content)["messages"][0]["content"].split(" tone.")[0].rsplit(" ", 1)[-1]

    language.rewrite("could you maybe fix the heater")
    assert tone() == "polite"  # nothing saved
    prefs.set_preference("reply_tone", "short")
    language.rewrite("could you maybe fix the heater")
    assert tone() == "short"
    language.rewrite("could you maybe fix the heater", "formal")  # the caller's tone wins
    assert tone() == "formal"


def test_homebase_loads_the_prefs_group_and_skips_trust():
    spec = importlib.util.spec_from_file_location("homebase_tools_prefs_test", SKILLS.parent / "tools.py")
    tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools)
    groups = {fn.__name__: fn.group for fn in tools.load_skills()}
    assert "trust" not in groups.values() and "_trust" not in groups.values()
    assert groups["set_preference"] == "prefs" and groups["get_preferences"] == "prefs"
