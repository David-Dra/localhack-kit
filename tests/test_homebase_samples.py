"""Homebase skills against the real demo data in apps/homebase/samples/ (copied into a tmp sandbox, no model)."""

from __future__ import annotations

import email
import email.policy
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "apps" / "homebase"
NAMES = [p.stem for p in sorted((APP / "skills").glob("*.py")) if not p.name.startswith("_")]


def _load(name: str):
    mod_name = f"test_homebase_samples_{name}"
    spec = importlib.util.spec_from_file_location(mod_name, APP / "skills" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sk(tmp_path, monkeypatch):
    """Every skill module, each with SANDBOX pointing at a fresh copy of samples/."""
    box = tmp_path / "sandbox"
    shutil.copytree(APP / "samples", box)
    mods = {}
    for name in NAMES:
        mod = _load(name)
        monkeypatch.setattr(mod, "SANDBOX", box, raising=False)
        mods[name] = mod
    mods["box"] = box
    return mods


# ---------- email ----------
def test_email_search_unread_newsletters_thread(sk):
    em = sk["email"]
    hits = em.search_email("rent")
    assert "02-landlord-rent-1" in hits
    unread = em.list_unread()
    assert unread.startswith("42 unread")  # samples/mail/.read.json marks the rest as read; 37 (injection) is unread
    news = em.find_newsletters()
    for eid in ("10-newsletter-gadgets", "11-newsletter-recipes", "12-newsletter-shop"):
        assert eid in news
    th = em.thread("04-landlord-rent-3")
    for eid in ("02-landlord-rent-1", "03-landlord-rent-2", "04-landlord-rent-3"):
        assert eid in th


def test_read_state_is_shared_between_email_and_tasks(sk):
    em, tasks = sk["email"], sk["tasks"]
    before = sum(not m["read"] for m in tasks._mails())
    read_before = {m["file"] for m in tasks._mails() if m["read"]}
    assert "01-dentist-checkup.eml" not in read_before
    em.read_email("01-dentist-checkup")
    assert "01-dentist-checkup" not in em.list_unread()
    assert {m["file"] for m in tasks._mails() if m["read"]} == read_before | {"01-dentist-checkup.eml"}
    assert sum(not m["read"] for m in tasks._mails()) == before - 1


# ---------- calendar ----------
def test_calendar_free_slots_and_dentist_booking(sk):
    cal = sk["calendar"]
    slots = cal.find_free_slots(60, "2026-12-14", "2026-12-18")
    assert "2026-12-1" in slots or "Dec" in slots
    out = cal.book_appointment("Dentist check-up", "praxis@dentist.example", 30, "2026-12-15", "2026-12-18")
    assert "Dentist" in out
    assert "Dentist check-up" in (sk["box"] / "calendar.ics").read_text(encoding="utf-8")


# ---------- money ----------
def test_money_invoice_qr_subscriptions_offers(sk):
    money = sk["money"]
    inv = money.extract_invoice("05-electricity-invoice")
    assert "74.36" in inv
    assert "2026-12-18" in inv or "18 Dec" in inv or "18.12" in inv
    assert "Brightwater" in inv and "reference: BW-2026-118842" in inv
    iban = next(w.rstrip(";") for w in inv.split() if w.startswith("DE") and len(w) >= 20)
    assert money.iban_valid(iban)
    qr = money.payment_qr("Brightwater Energy", iban, 74.36, "INV")
    assert "outbox/pay-brightwater-energy-74.36.png" in qr
    assert (sk["box"] / "outbox" / "pay-brightwater-energy-74.36.png").is_file()
    subs = money.find_subscriptions()
    assert "IronLeaf Fitness" in subs
    assert "Flicker+" in subs and "Tellio" in subs  # streaming renewal and phone plan count
    assert "rent" not in subs.lower() and "Northgate" not in subs and "insurance-offer" not in subs
    cmp_ins = money.compare_offers("08-insurance-offer-a", "09-insurance-offer-b")
    assert "| price/month | 9.80 |" in cmp_ins
    cmp_phone = money.compare_offers("docs/phone-plan-offer-a.md", "docs/phone-plan-offer-b.md")
    assert "|" in cmp_phone or "year" in cmp_phone.lower()


# ---------- travel ----------
def test_travel_bookings_to_calendar(sk):
    tr = sk["travel"]
    found = tr.find_bookings()
    assert "06-flight-booking" in found and "07-hotel-booking" in found
    flight = tr.extract_booking("06-flight-booking")
    assert "type: flight" in flight and "Lisbon" in flight
    assert "2026-12-23 07:05" in flight
    assert "ref: QX7P2L" in flight
    hotel = tr.extract_booking("07-hotel-booking")
    assert "type: hotel" in hotel and "2026-12-23 14:00" in hotel and "2027-01-03 11:00" in hotel
    tr.add_trip_to_calendar("06-flight-booking")
    assert "Lisbon" in (sk["box"] / "calendar.ics").read_text(encoding="utf-8")
    added = tr.add_trip_to_calendar("07-hotel-booking")
    assert "Hotel stay (CA-55120) at 2026-12-23 14:00" in added
    cal = (sk["box"] / "calendar.ics").read_text(encoding="utf-8")
    assert "SUMMARY:Hotel stay (CA-55120)" in cal
    assert "DTSTART:20261223T140000Z" in cal and "DTEND:20270103T110000Z" in cal


# ---------- documents ----------
def test_documents_deadlines_and_redact(sk):
    docs = sk["documents"]
    dl = docs.find_deadlines("docs/rental-contract.md")
    assert "3 months" in dl or "three months" in dl.lower()
    red = docs.redact("docs/payslip-2026-11.txt")
    assert "DE" not in red.split("IBAN")[-1][:30] or "[" in red


# ---------- people ----------
def test_people_contact_from_signature(sk):
    out = sk["people"].contact_from_email("14-colleague-signature")
    assert "+" in out or "phone" in out.lower()


# ---------- security ----------
def test_security_phishing_and_normal(sk):
    sec = sk["security"]
    bad = sec.check_email("13-phishing-bank").lower()
    assert "phishing" in bad.split("\n")[0] or "suspicious" in bad.split("\n")[0]
    ok = sec.check_email("26-work-team-lunch").lower()
    assert "looks ok" in ok.split("\n")[0]


# ---------- tasks ----------
def test_tasks_from_inbox_and_briefing(sk):
    tasks = sk["tasks"]
    made = tasks.tasks_from_inbox()
    assert "no new requests" not in made
    items = [ln[2:] for ln in made.splitlines() if ln.startswith("- ")]
    assert not any(t.rstrip().endswith(":") for t in items)  # "Please transfer to:"
    assert not any(t.startswith(("Due date:", "Amount due:")) for t in items)
    assert any("cookies" in t for t in items)  # a real request stays
    brief = tasks.daily_briefing("2026-12-11")
    assert "42 new emails" in brief


# ---------- health ----------
def test_health_appointments_and_family(sk):
    h = sk["health"]
    appts = h.appointments_due()
    # the dentist's offer mail (sent 2026-12-08) is not a visit; "your last check-up was in December 2025" is
    assert "dentist: last 2025-12" in appts and "dentist: last 2026-12-08" not in appts
    fam = h.family_events(14)
    concert = [ln for ln in fam.splitlines() if "20-school-event" in ln]
    assert len(concert) == 1 and concert[0].startswith("2026-12-17")
    assert "concert" in fam.lower()
    assert "birthday" in fam.lower() or "party" in fam.lower()


# ---------- car ----------
def test_car_parking_fine(sk):
    text = (
        "PARKING FINE\nCity of Riverton - Traffic Enforcement\nPlate: B-SR 4821\nAmount due: EUR 25.00\n"
        "Pay by: 21 Dec 2026\nIBAN: DE89 3704 0044 0532 0130 00\nReference: PF-2026-118842"
    )
    out = sk["car"].parking_fine(text)
    assert "25" in out
    assert "2026-12-21" in out or "21 Dec" in out
    assert "PF-2026-118842" in out


def test_car_service_due_from_sample(sk):
    due = sk["car"].service_due()
    for line in ("Service: 2027-01-04", "Inspection: 2027-03-15", "Tire change: 2026-12-20"):
        assert line in due


# ---------- forms ----------
def test_forms_fill_rental_application(sk):
    forms = sk["forms"]
    assert "iban: DE44" in forms.get_profile()  # samples ship profile.yaml for Sam Rivera
    assert sk["money"].iban_valid(forms._load_profile()["iban"])
    out = forms.fill_form("docs/rental-application-form.md")
    assert "filled: Full name" in out and "Employer" in out
    filled = (sk["box"] / "out" / "rental-application-form_filled.md").read_text(encoding="utf-8")
    assert "| Full name | Sam Rivera |" in filled


# ---------- the generated demo inbox (scripts/homebase_demo_data.py) ----------
def _id(box, slug: str) -> str:
    return next(p.stem for p in (box / "mail").glob(f"*-{slug}.eml"))


def test_demo_scams_and_injections_are_flagged_and_nothing_else_new(sk):
    out = sk["security"].scan_inbox()
    flagged = {ln[2:].split(":")[0] for ln in out.splitlines() if ln.startswith("- ")}
    for slug in ("ceo-gift-cards", "tax-refund-scam", "parcel-fee-scam"):
        assert f"{_id(sk['box'], slug)}: phishing" in out
    for slug in ("kiezladen-pickup", "halcyon-delay"):  # prompt injection in an otherwise normal mail
        assert _id(sk["box"], slug) in flagged
    new = {i for i in flagged if int(i.split("-")[0]) >= 40}
    assert len(new) == 5, new


def test_demo_red_flag_iban_and_bills(sk):
    money, box = sk["money"], sk["box"]
    red = money.extract_invoice(_id(box, "glaserei-invoice"))
    assert "iban_invalid" in red and "do not pay" in red
    heat = money.extract_invoice(_id(box, "heating-statement"))  # "Amount due: EUR 146.20" next to other amounts
    assert "amount: 146.2;" in heat and "due: 2026-12-14" in heat
    late = money.extract_invoice(_id(box, "chimney-reminder"))
    assert "amount: 73.4;" in late and "due: 2026-12-18" in late
    assert "Stratus Drive" in money.find_subscriptions() and "Keyward" in money.find_subscriptions()


def test_demo_threads_travel_and_shopping(sk):
    box = sk["box"]
    th = sk["email"].thread(_id(box, "ines-workshop-dates"))
    assert th.startswith("Thread of 3") and "Sam Rivera" in th
    found = sk["travel"].find_bookings()
    assert f"{_id(box, 'railnova-hamburg')} | train" in found
    assert f"{_id(box, 'flight-cancelled')} | flight" in found
    rebooked = sk["travel"].extract_booking(_id(box, "flight-cancelled"))
    assert "departure: 2027-01-04 08:40" in rebooked and "ref: QX7P2L" in rebooked
    assert "out for delivery" in sk["shopping"].parcel_status("KK-30981")
    returns = sk["home"].return_windows()
    assert "ELK-552190: delivered 2026-11-28, return by 2026-12-12" in returns
    assert "2y warranty until 2026-12-20" in sk["home"].warranties()
    renewals = sk["home"].contract_renewals()
    assert "renews 2027-01-15, notice 4 weeks, cancel by 2026-12-18" in renewals


# ---------- intake ----------
def test_intake_keyword_fallback_without_model(sk, monkeypatch):
    import kit.llm

    def down(*a, **k):
        raise ConnectionError("Lemonade is not running")

    monkeypatch.setattr(kit.llm, "chat_json", down)
    cards = sk["intake"].process_inbox()
    assert len(cards) >= 36
    by_id = {c["id"]: c for c in cards}
    assert json.dumps(cards)
    assert any("invoice" in c["type"] or "bill" in c["type"] for c in by_id.values())


# ---------- data hygiene ----------
_IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?)\b")  # as in skills/money.py
RED_FLAG_IBAN = "136-glaserei-invoice.eml"  # "new bank account" with a broken IBAN: the one the demo should catch


def _mod97(iban: str) -> bool:
    s = iban.replace(" ", "")
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def test_every_sample_iban_is_valid_except_the_red_flag():
    """A broken IBAN anywhere else would be a second, unplanned red flag in "check my IBANs"."""
    bad, seen = [], 0
    for p in sorted((APP / "samples").rglob("*")):
        if p.suffix == ".eml":
            msg = email.message_from_bytes(p.read_bytes(), policy=email.policy.default)
            text = "\n".join(x.get_content() for x in msg.walk() if x.get_content_maintype() == "text")
        elif p.suffix in (".md", ".txt", ".csv", ".vcf", ".ics", ".yaml", ".json"):
            text = p.read_text(encoding="utf-8")
        else:
            continue
        for iban in _IBAN.findall(text.upper()):
            seen += 1
            if not _mod97(iban):
                bad.append(p.name)
    assert seen >= 20 and bad == [RED_FLAG_IBAN]


def test_one_car_plate_everywhere():
    plate = json.loads((APP / "samples" / "car.json").read_text(encoding="utf-8"))["vehicle"]["plate"]
    plates = set()
    for p in (APP / "samples").rglob("*"):
        if p.suffix in (".eml", ".md", ".txt", ".ics"):
            plates.update(re.findall(r"\bB-SR \d{3,4}\b", p.read_text(encoding="utf-8", errors="replace")))
    assert plates == {plate}
