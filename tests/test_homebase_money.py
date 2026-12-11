"""homebase money skill: IBAN check, EPC payload, invoice extraction, expenses, subscriptions, offers."""

import csv
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def money(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_money", ROOT / "apps/homebase/skills/money.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    (tmp_path / "mail").mkdir()
    (tmp_path / "docs").mkdir()
    return mod


INVOICE = """From: Stadtwerke Muster <billing@stadtwerke.example>
Subject: Invoice 2026-1142
Date: Mon, 02 Nov 2026 09:00:00 +0100
Content-Type: text/plain; charset=utf-8

Dear customer,

your electricity invoice for October.
Invoice no. RE-2026-1142
Account holder: Stadtwerke Muster GmbH
IBAN: DE89 3704 0044 0532 0130 00
BIC: COBADEFFXXX
Total amount due: 84,50 EUR
Due by 2026-11-20
"""


def test_iban_validation(money):
    assert money.iban_valid("DE89 3704 0044 0532 0130 00")
    assert money.iban_valid("GB82WEST12345698765432")
    assert not money.iban_valid("DE89 3704 0044 0532 0130 01")
    assert not money.iban_valid("not an iban")


def test_epc_payload(money):
    p = money.epc_payload("Stadtwerke Muster GmbH", "DE89 3704 0044 0532 0130 00", 84.5, "RE-2026-1142", "COBADEFFXXX")
    assert p.split("\n") == [
        "BCD", "002", "1", "SCT", "COBADEFFXXX", "Stadtwerke Muster GmbH",
        "DE89370400440532013000", "EUR84.50", "", "", "RE-2026-1142",
    ]  # fmt: skip
    with pytest.raises(ValueError):
        money.epc_payload("X", "DE89370400440532013001", 1.0)


def test_payment_qr_writes_png(money, tmp_path):
    out = money.payment_qr("Stadtwerke Muster GmbH", "DE89370400440532013000", 84.5, "RE-2026-1142")
    pngs = list((tmp_path / "outbox").glob("*.png"))
    assert len(pngs) == 1 and pngs[0].read_bytes()[:4] == b"\x89PNG"
    assert "nothing was paid" in out


def test_extract_invoice_from_email(money, tmp_path):
    (tmp_path / "mail" / "stadtwerke.eml").write_text(INVOICE, encoding="utf-8")
    out = money.extract_invoice("stadtwerke")
    assert "iban: DE89370400440532013000" in out
    assert "bic: COBADEFFXXX" in out
    assert "amount: 84.5" in out and "currency: EUR" in out
    assert "due: 2026-11-20" in out
    assert "reference: RE-2026-1142" in out
    assert "payee: Stadtwerke Muster GmbH" in out


def test_extract_invoice_rejects_outside(money):
    with pytest.raises(ValueError):
        money.extract_invoice("../../etc/passwd")


def test_expenses_and_summary(money, tmp_path):
    (tmp_path / "mail" / "stadtwerke.eml").write_text(INVOICE, encoding="utf-8")
    (tmp_path / "docs" / "receipt.txt").write_text(
        "Receipt\nREWE Supermarket\n2026-11-05\nTotal: 23.40 EUR\n", encoding="utf-8"
    )
    assert "2 expenses" in money.expense_table()
    rows = list(csv.DictReader(open(tmp_path / "out" / "expenses.csv", encoding="utf-8")))
    cats = {r["category"] for r in rows}
    assert cats == {"utilities", "groceries"}
    summary = money.spending_summary("groceries")
    assert "23.40" in summary and "utilities" not in summary
    assert "107.90" in money.spending_summary("")


def test_find_subscriptions(money, tmp_path):
    (tmp_path / "mail" / "stream.eml").write_text(
        "From: StreamFlix <no-reply@streamflix.example>\nSubject: Your subscription renews soon\n\n"
        "Your membership renews on 2026-12-01 at 12.99 EUR per month.\n",
        encoding="utf-8",
    )
    out = money.find_subscriptions()
    assert "155.88" in out and "renews 2026-12-01" in out


def test_compare_offers(money, tmp_path):
    (tmp_path / "docs" / "a.txt").write_text(
        "Fiber 100\n29.99 EUR per month\n24 month term\nSetup fee 49.00 EUR\nIncludes: router\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "b.txt").write_text("Fiber 100 Plus\n34.99 EUR/month\n12 month term\n", encoding="utf-8")
    out = money.compare_offers("a.txt", "b.txt")
    assert "29.99" in out and "34.99" in out and "408.88" in out and "419.88" in out
    assert "a.txt is 11.00 cheaper" in out
    assert "router" in out


def test_tools_have_args_docs(money):
    assert money.GROUP == "money"
    for fn in money.TOOLS:
        assert fn.__doc__
