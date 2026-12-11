"""Homebase people skill: vCard round trip, contact tools, signature parsing, birthdays."""

import datetime as dt
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def people(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_people", ROOT / "apps/homebase/skills/people.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    return mod


V4 = (
    "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Anna Weber\r\nN:Weber;Anna;;;\r\nEMAIL;TYPE=work:anna@acme.com\r\n"
    "TEL;TYPE=cell:+49 151 2345678\r\nORG:Acme GmbH\r\nBDAY:1990-12-15\r\n"
    "ADR;TYPE=work:;;Hauptstr. 1;Berlin;;10115;\r\n DE\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nN:Smith;John;;;\r\nEMAIL:john@example.org\r\nBDAY:--0101\r\nEND:VCARD\r\n"
)


def test_module_shape(people):
    assert people.GROUP == "people"
    assert {t.__name__ for t in people.TOOLS} == {
        "find_contact",
        "add_contact",
        "update_contact",
        "contact_from_email",
        "export_contact",
        "birthdays_coming",
    }
    for t in people.TOOLS:
        assert "Args:" in (t.__doc__ or ""), t.__name__


def test_parse_vcard_3_and_4(people):
    cards = people.parse_vcards(V4)
    assert cards[0]["name"] == "Anna Weber"
    assert cards[0]["phone"] == "+49 151 2345678"
    assert cards[0]["address"] == "Hauptstr. 1, Berlin, 10115, DE"
    assert cards[1]["name"] == "John Smith"  # built from N when FN is missing


def test_roundtrip_with_escapes(people):
    c = {"name": "Zoë O'Neil", "org": "Foo, Bar; Baz", "note": "line1\nline2"}
    assert people.parse_vcards(people.to_vcard(c)) == [c]


def test_add_find_update(people, tmp_path):
    assert people.add_contact("Anna Weber", email="anna@acme.com", org="Acme") == "added Anna Weber"
    assert "filled in phone" in people.add_contact("Anna Weber", phone="+49 30 123456")
    assert "acme.com" in people.find_contact("acme")
    assert people.find_contact("nobody").startswith("no contact")
    assert "title = CTO" in people.update_contact("anna", "title", "CTO")
    assert "CTO" in people.find_contact("Anna")
    assert (tmp_path / "contacts.vcf").read_text().startswith("BEGIN:VCARD")
    with pytest.raises(ValueError):
        people.update_contact("Anna", "shoe size", "42")
    with pytest.raises(ValueError):
        people.update_contact("Bob", "phone", "1")
    with pytest.raises(ValueError):
        people.add_contact("X", email="not-an-email")


def test_export_contact(people, tmp_path):
    people.add_contact("Anna Weber", email="anna@acme.com")
    assert people.export_contact("Anna") == "saved out/anna-weber.vcf"
    text = (tmp_path / "out" / "anna-weber.vcf").read_text()
    assert people.parse_vcards(text)[0]["email"] == "anna@acme.com"


MAIL = """From: Lukas Brandt <lukas.brandt@nordlicht.io>
To: me@home.local
Subject: Quote for the garden

Hi,

the quote is attached.

Best regards,
Lukas Brandt
Head of Sales, Nordlicht Solar GmbH
Tel: +49 40 555 1234
Elbchaussee 12, 22763 Hamburg
www.nordlicht.io
"""


def test_contact_from_email(people, tmp_path):
    (tmp_path / "mail").mkdir()
    (tmp_path / "mail" / "m1.eml").write_text(MAIL)
    out = people.contact_from_email("m1")
    assert out.startswith("added Lukas Brandt")
    c = people.parse_vcards((tmp_path / "contacts.vcf").read_text())[0]
    assert c["title"] == "Head of Sales"
    assert c["org"] == "Nordlicht Solar GmbH"
    assert c["phone"] == "+49 40 555 1234"
    assert c["address"] == "Elbchaussee 12, 22763 Hamburg"
    assert c["website"] == "www.nordlicht.io"
    assert c["email"] == "lukas.brandt@nordlicht.io"
    # second time merges instead of duplicating
    assert "already" in people.contact_from_email("m1.eml")
    assert len(people.parse_vcards((tmp_path / "contacts.vcf").read_text())) == 1
    with pytest.raises(ValueError):
        people.contact_from_email("../contacts")
    with pytest.raises(ValueError):
        people.contact_from_email("missing")


def test_signature_after_dashes(people):
    body = "Thanks!\n\n-- \nMaria Rossi\nArchitect | Studio Uno\nMobile: 0170 1234567\nhttps://studio-uno.it\n"
    c = people.parse_signature(body, "Maria Rossi", "maria@studio-uno.it")
    assert c["name"] == "Maria Rossi"
    assert (c["title"], c["org"]) == ("Architect", "Studio Uno")
    assert c["phone"] == "0170 1234567"
    assert c["website"] == "https://studio-uno.it"


def test_birthdays_coming(people, tmp_path, monkeypatch):
    (tmp_path / "contacts.vcf").write_text(V4)
    monkeypatch.setattr(people, "_today", lambda: dt.date(2026, 12, 11))
    assert people.birthdays_coming(7) == "2026-12-15 Anna Weber (in 4 days)"
    out = people.birthdays_coming(30)
    assert out.splitlines()[1] == "2027-01-01 John Smith (in 21 days)"
    assert people.birthdays_coming(1).startswith("no birthdays")
    with pytest.raises(ValueError):
        people.update_contact("Anna", "birthday", "soon")
