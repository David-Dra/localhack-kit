import importlib.util
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "shopping.py"


@pytest.fixture
def shop(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_shopping", SKILL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    return mod


def _mail(tmp_path, name, sender, subject, date, body):
    d = tmp_path / "mail"
    d.mkdir(exist_ok=True)
    (d / name).write_text(
        f"From: {sender}\nTo: me@home.test\nSubject: {subject}\nDate: {date}\n"
        f"Content-Type: text/plain; charset=utf-8\n\n{body}",
        encoding="utf-8",
    )


def test_module_shape(shop):
    assert shop.GROUP == "shopping"
    assert {f.__name__ for f in shop.TOOLS} == {
        "add_to_list",
        "show_list",
        "remove_from_list",
        "orders",
        "parcel_status",
        "receipt_items",
        "split_bill",
    }
    for f in shop.TOOLS:
        assert f.__doc__


def test_list_add_show_remove(shop, tmp_path):
    assert "empty" in shop.show_list()
    assert "Added milk, 2 eggs" in shop.add_to_list("milk, 2 eggs")
    assert shop.add_to_list("Milk") == "Nothing new to add."
    assert (tmp_path / "shopping.md").read_text().count("- [ ]") == 2
    assert "- 2 eggs" in shop.show_list()
    assert "Removed 2 eggs" in shop.remove_from_list("eggs")
    assert "not on the list" in shop.remove_from_list("bread")
    assert "milk" in shop.show_list() and "eggs" not in shop.show_list()


def test_orders_and_parcel_status(shop, tmp_path):
    _mail(
        tmp_path,
        "1.eml",
        "Gadget Shop <shop@gadget.test>",
        "Your order A1234 is confirmed",
        "Thu, 10 Dec 2026 09:00:00 +0100",
        "Order number: A1234\n- 1 x USB cable\n- 2 x Batteries\nTotal: 19.90 EUR\n",
    )
    _mail(
        tmp_path,
        "2.eml",
        "Gadget Shop <shop@gadget.test>",
        "Your order A1234 has shipped",
        "Fri, 11 Dec 2026 08:00:00 +0100",
        "Order number: A1234\nTracking number: 1Z999AA10123456784\nStatus: in transit\nDelivery: 14 Dec 2026\n",
    )
    _mail(tmp_path, "3.eml", "Friend <f@x.test>", "Lunch?", "Fri, 11 Dec 2026 10:00:00 +0100", "See you at noon.")
    out = shop.orders()
    assert out.startswith("2 order mails")
    assert "USB cable" in out and "19.90 EUR" in out and "1Z999AA10123456784" in out and "14 Dec 2026" in out
    assert "Lunch" not in out
    status = shop.parcel_status("A1234")
    assert "in transit" in status and "14 Dec 2026" in status and "2.eml" in status
    assert "No shipping mail" in shop.parcel_status("ZZZ999")


def test_orders_none(shop):
    assert shop.orders() == "No order or shipping mails found."


def test_receipt_items_total_check(shop):
    out = shop.receipt_items("2 x Milk 2.40\nBread 3,10\nVAT 0.50\nTOTAL 5.50")
    assert "- Milk: 2 x, 2.40" in out and "- Bread: 1 x, 3.10" in out
    assert "Printed total 5.50 matches" in out
    assert "does NOT match" in shop.receipt_items("Milk 1.00\nTotal: 2.00")
    assert "No item lines" in shop.receipt_items("hello")


def test_split_bill(shop):
    assert "Each of 4 pays 27.50" in shop.split_bill(100, 4, 10)
    out = shop.split_bill(10, 3)
    assert "3.33" in out and "1 of them pay 3.34" in out
    assert "at least one" in shop.split_bill(10, 0)
