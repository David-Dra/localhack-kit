"""homebase "home" skill: warranties, returns, contracts, drafts and meter readings on a temp sandbox."""

import importlib.util
from datetime import date, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("homebase_home", ROOT / "apps/homebase/skills/home.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _eml(folder: Path, name: str, sender: str, subject: str, body: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(f"From: {sender}\nTo: me@home.test\nSubject: {subject}\n\n{body}\n", encoding="utf-8")


@pytest.fixture
def home(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    mail = tmp_path / "mail"
    delivered = date.today() - timedelta(days=5)
    _eml(
        mail,
        "laptop.eml",
        "shop@laptops.test",
        "Your order: Laptop X1",
        "Purchase date: 2025-03-10\nThis product comes with 2 years warranty.",
    )
    _eml(
        mail,
        "shoes.eml",
        "orders@shoes.test",
        "Delivered: Running shoes",
        f"Your parcel was delivered on {delivered.isoformat()}.\nYou can return it within 30 days return policy.",
    )
    _eml(
        mail,
        "gym.eml",
        "info@gym.test",
        "Gym membership",
        "Your fitness membership renews on 2027-03-01.\nNotice period: 3 months.",
    )
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "kaffee.txt").write_text("Kaffeemaschine\nKaufdatum: 01.06.2024\n3 Jahre Garantie\n", encoding="utf-8")
    return mod, tmp_path, delivered


def test_module_shape(home):
    mod, _, _ = home
    assert mod.GROUP == "home"
    for fn in mod.TOOLS:
        assert fn.__doc__ and callable(fn)
    assert mod.draft_return_request.__doc__.count("Args:") == 1


def test_warranties_find_mail_and_german_docs(home):
    mod, root, _ = home
    out = mod.warranties()
    assert "Laptop X1" in out and "2027-03-10" in out
    assert "Kaffeemaschine" in out and "2027-06-01" in out
    assert (root / "home.json").exists()


def test_return_windows_and_draft(home):
    mod, root, delivered = home
    out = mod.return_windows()
    assert "Running shoes" in out and (delivered + timedelta(days=30)).isoformat() in out
    msg = mod.draft_return_request("shoes")
    assert "outbox/drafts/return-" in msg
    draft = next((root / "outbox/drafts").glob("return-*.eml"))
    parsed = BytesParser(policy=policy.default).parsebytes(draft.read_bytes())
    assert parsed["To"] == "orders@shoes.test"
    with pytest.raises(ValueError):
        mod.draft_return_request("nothing-like-this")


def test_dates_written_with_month_names():
    mod = _load()
    for text in ("delivered on 3 December 2026.", "geliefert am 3. Dezember 2026", "Delivered December 3, 2026"):
        assert mod._parse_date(text) == date(2026, 12, 3), text
    assert mod._parse_date("on 2026-12-05, not 3 Dec 2026") == date(2026, 12, 5)  # the first date wins
    assert mod._parse_date("no date in May") is None


def test_the_sample_parcel_mail_has_a_return_window(tmp_path, monkeypatch):
    mod = _load()
    (tmp_path / "mail").mkdir()
    sample = ROOT / "apps/homebase/samples/mail/18-parcel-return.eml"
    (tmp_path / "mail" / sample.name).write_bytes(sample.read_bytes())
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    out = mod.return_windows()
    assert "delivered 2026-12-03, return by 2026-12-17" in out and "18-parcel-return.eml" in out


def test_contracts_and_cancellation(home):
    mod, root, _ = home
    out = mod.contract_renewals()
    assert "gym" in out and "2027-03-01" in out and "cancel by 2026-12-01" in out
    msg = mod.draft_cancellation("gym")
    assert "letter:" in msg and "draft:" in msg
    assert list((root / "outbox/drafts").glob("cancel-*.md"))
    assert list((root / "outbox/drafts").glob("cancel-*.eml"))


def test_meter_reading_consumption(home):
    mod, _, _ = home
    assert "first reading" in mod.meter_reading("Electricity", 1000, "2026-01-01")
    out = mod.meter_reading("electricity", 1100, "2026-01-11")
    assert "100 used since 2026-01-01" in out and "10.00/day" in out
    with pytest.raises(ValueError):
        mod.meter_reading("gas", 1, "yesterday")
