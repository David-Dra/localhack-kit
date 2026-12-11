import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "car.py"
_spec = importlib.util.spec_from_file_location("homebase_car", _PATH)
car = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(car)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(car, "SANDBOX", tmp_path)
    return tmp_path


def test_module_shape():
    assert car.GROUP == "car"
    assert [f.__name__ for f in car.TOOLS] == ["log_fuel", "service_due", "parking_fine", "car_costs"]


def test_log_fuel_consumption(sandbox):
    assert "next fill-up" in car.log_fuel(40, 70, 10000)
    out = car.log_fuel(30, 54, 10500)
    assert "500 km" in out and "6.0 l/100km" in out and "0.108 per km" in out
    assert "not past" in car.log_fuel(10, 20, 10400)
    assert len(json.loads((sandbox / "car.json").read_text())["fuel"]) == 2


def test_service_due_record_and_mail(sandbox):
    soon = date.today() + timedelta(days=10)
    later = date.today() + timedelta(days=40)
    (sandbox / "car.json").write_text(json.dumps({"vehicle": {"next_inspection": later.isoformat()}}))
    (sandbox / "mail").mkdir()
    (sandbox / "mail" / "a.eml").write_text(
        f"Subject: Your car service appointment\n\nSee you on {soon.strftime('%d.%m.%Y')}.\n"
    )
    (sandbox / "mail" / "b.eml").write_text("Subject: Lunch\n\nOn 2030-01-01.\n")
    out = car.service_due().splitlines()
    assert out[0].startswith("Mail: Your car service appointment") and "in 10 days" in out[0]
    assert out[1].startswith("Inspection") and "in 40 days" in out[1]
    assert len(out) == 2


def test_service_due_empty(sandbox):
    assert "No service dates" in car.service_due()


def test_parking_fine(sandbox):
    text = "Parking violation. Vehicle B-AB 1234. Reference: AZ-2026/4711. Pay 35,00 EUR by 24.12.2026."
    out = car.parking_fine(text)
    assert "Amount: 35.00 EUR" in out
    assert "Deadline: 2026-12-24" in out
    assert "Reference: AZ-2026/4711" in out
    assert "Plate: B-AB 1234" in out
    assert "fine: 35.00" in car.car_costs(1)


def test_parking_fine_nothing(sandbox):
    assert car.parking_fine("hello").count("not found") == 4
    assert not (sandbox / "car.json").exists()


def test_car_costs(sandbox):
    old = (date.today() - timedelta(days=400)).isoformat()
    costs = [
        {"date": old, "kind": "fuel", "amount": 99},
        {"date": date.today().isoformat(), "kind": "service", "amount": 200},
    ]
    (sandbox / "car.json").write_text(json.dumps({"costs": costs}))
    out = car.car_costs(12)
    assert "service: 200.00" in out and "fuel" not in out and "total: 200.00" in out
    assert "at least 1" in car.car_costs(0)
