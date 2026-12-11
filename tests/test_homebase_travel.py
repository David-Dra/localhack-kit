"""apps/homebase/skills/travel.py: bookings from .eml files, itinerary, calendar, time zones, packing."""

import importlib.util
from pathlib import Path

import pytest

from kit.capabilities.agent import tool_schema

PATH = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "travel.py"

FLIGHT = """From: bookings@air.example
To: me@example.com
Subject: Your flight booking confirmation

Thanks for flying with us.
Booking reference: ABC123
From: Berlin (BER)
To: London (LHR)
Departure: 2026-12-20 08:15 Europe/Berlin
Arrival: 2026-12-20 09:30 Europe/London
"""

HOTEL = """From: stay@hotel.example
Subject: Hotel reservation confirmed

Your room is booked.
Confirmation number: H-77
Check-in: 2026-12-20 15:00 Europe/London
Check-out: 2026-12-22 11:00 Europe/London
Address: 1 Strand, London
"""

NEWSLETTER = """From: news@example.com
Subject: Weekly news

Nothing to book here.
"""


@pytest.fixture
def travel(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_travel_test", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    mail = tmp_path / "mail"
    mail.mkdir()
    (mail / "flight1.eml").write_text(FLIGHT)
    (mail / "hotel1.eml").write_text(HOTEL)
    (mail / "news.eml").write_text(NEWSLETTER)
    return mod


def test_group_and_schemas(travel):
    assert travel.GROUP == "travel"
    names = {fn.__name__ for fn in travel.TOOLS}
    assert names == {"find_bookings", "extract_booking", "itinerary", "add_trip_to_calendar", "local_time",
                     "packing_list"}  # fmt: skip
    schema = tool_schema(travel.local_time)["function"]
    assert schema["parameters"]["properties"]["from_zone"]["description"].startswith("IANA")


def test_find_bookings(travel):
    out = travel.find_bookings()
    assert "flight1 | flight" in out
    assert "hotel1 | hotel" in out
    assert "news" not in out


def test_extract_flight(travel):
    out = travel.extract_booking("flight1")
    assert "type: flight" in out
    assert "ref: ABC123" in out
    assert "from: Berlin (BER)" in out and "to: London (LHR)" in out
    assert "departure: 2026-12-20 08:15 CET" in out
    assert "arrival: 2026-12-20 09:30 GMT" in out


def test_extract_hotel(travel):
    out = travel.extract_booking("hotel1.eml")
    assert "type: hotel" in out
    assert "check-in: 2026-12-20 15:00" in out and "check-out: 2026-12-22 11:00" in out
    assert "address: 1 Strand, London" in out


def test_extract_unknown_id(travel):
    with pytest.raises(ValueError, match="no email"):
        travel.extract_booking("../../etc/passwd")


def test_add_trip_to_calendar(travel, tmp_path):
    out = travel.add_trip_to_calendar("flight1")
    assert "added 1 event" in out
    cal = (tmp_path / "calendar.ics").read_text()
    assert cal.startswith("BEGIN:VCALENDAR") and cal.rstrip().endswith("END:VCALENDAR")
    assert "DTSTART:20261220T071500Z" in cal  # 08:15 Berlin = 07:15 UTC
    assert "TRIGGER:-PT1440M" in cal  # check-in reminder 24 h before
    assert (tmp_path / "outbox" / "flight1.ics").is_file()
    travel.add_trip_to_calendar("hotel1")
    cal = (tmp_path / "calendar.ics").read_text()
    assert cal.count("BEGIN:VEVENT") == 2 and cal.count("END:VCALENDAR") == 1


def test_add_to_existing_calendar(travel, tmp_path):
    (tmp_path / "calendar.ics").write_text(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    travel.add_trip_to_calendar("flight1")
    cal = (tmp_path / "calendar.ics").read_text()
    assert cal.count("BEGIN:VEVENT") == 2 and "UID:x" in cal


def test_itinerary_by_name_and_dates(travel, tmp_path):
    out = travel.itinerary("London")
    assert "out/itinerary-london.md" in out
    md = (tmp_path / "out" / "itinerary-london.md").read_text()
    assert "## Sunday 2026-12-20" in md and "Flight Berlin (BER) -> London (LHR)" in md
    assert "## Tuesday 2026-12-22" in md and "Hotel check-out" in md
    assert "entries" in travel.itinerary("2026-12-19..2026-12-21")
    assert "no bookings" in travel.itinerary("Tokyo")


def test_local_time(travel):
    out = travel.local_time("2026-12-20 08:15", "Europe/Berlin", "America/New_York")
    assert "2026-12-20 02:15 EST" in out
    with pytest.raises(ValueError, match="time zone"):
        travel.local_time("08:00", "Mars/Base", "UTC")


def test_packing_list(travel):
    out = travel.packing_list("Alps ski trip", 4, "ski")
    assert "- [ ] passport / ID" in out and "thermal layers" in out and "5x socks" in out
    assert "swimwear" in travel.packing_list("Mallorca", 7, "beach")
    with pytest.raises(ValueError):
        travel.packing_list("x", -1)
