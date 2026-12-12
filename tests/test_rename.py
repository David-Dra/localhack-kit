"""Rename proposals (kit/rename.py): names that carry the data, proposed in the background, nothing changed on disk."""

from __future__ import annotations

import os
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

from kit import llm, rename
from kit.config import ROOT


@pytest.fixture
def setup(root: Path, monkeypatch):
    """A test root with the real rename rules and one folder to scan."""
    shutil.copytree(ROOT / "apps" / "_rename", root / "apps" / "_rename")
    folder = root / "scan-me"
    folder.mkdir()
    (root / "runs" / "rename").mkdir(parents=True)
    (root / "runs" / "rename" / "roots.yaml").write_text(yaml.safe_dump({"docs": str(folder)}))
    answers: dict[str, dict] = {}

    def fake_chat_json(cfg, messages, schema, **kw):
        text = messages[-1]["content"]
        data = next((a for key, a in answers.items() if key in text), None)
        assert data is not None, "no fake answer for this file"
        return llm.Result("", 5, "mac-chat", data=data, schema="enforced")

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)
    return folder, answers


def answer(**kw) -> dict:
    base = {"date": "", "area": "other", "type": "", "party": "", "extra": "", "confidence": 0.9, "reason": "test"}
    return {**base, **kw}


def test_name_follows_the_pattern(cfg, setup):
    folder, answers = setup
    (folder / "scan001.txt").write_text("Telekom Rechnung vom 14.03.2026, Betrag 39,95 EUR")
    answers["Telekom Rechnung"] = answer(date="2026-03-14", area="finance", type="Rechnung", party="Telekom")
    out = rename.scan(cfg, "docs")
    assert out["proposed"] == 1
    (p,) = rename.proposals(cfg.root)
    assert p["new"] == "2026-03-14_finance_rechnung_telekom.txt"
    assert p["old"] == "scan001.txt" and p["date_source"] == "content" and p["status"] == "pending"


def test_umlauts_and_spaces_are_normalised():
    rules = {"generic_areas": {}, "max_length": 120}
    name, _ = rename.build_name(
        answer(date="2025-11-02", area="flat", type="Übersicht Größe", party="Möbel Höffner & Co."),
        ".pdf",
        date(2025, 11, 3),
        rules,
    )
    assert name == "2025-11-02_flat_uebersicht-groesse_moebel-hoeffner-co.pdf"


def test_health_and_finance_names_stay_generic(cfg, setup):
    folder, answers = setup
    (folder / "lab.txt").write_text("Laborbefund: Diabetes mellitus Typ 2, HbA1c 7,9 %, Dr. Weber")
    answers["Laborbefund"] = answer(
        date="2026-02-01", area="health", type="Diabetes Befund", party="Dr Weber", extra="HbA1c 7.9"
    )
    (folder / "bank.txt").write_text("Kontoauszug 03/2026, Saldo 1.234,56 EUR, IBAN DE89 3704 0044")
    answers["Kontoauszug"] = answer(
        date="2026-03-31", area="finance", type="Kontoauszug", party="Sparkasse", extra="Saldo 1234.56"
    )
    rename.scan(cfg, "docs")
    names = {p["old"]: p["new"] for p in rename.proposals(cfg.root)}
    assert names["lab.txt"] == "2026-02-01_health_befund.txt"
    assert names["bank.txt"] == "2026-03-31_finance_kontoauszug_sparkasse.txt"
    joined = " ".join(names.values())
    assert "diabetes" not in joined and "1234" not in joined and "weber" not in joined


def test_file_date_is_used_when_content_has_none(cfg, setup):
    folder, answers = setup
    f = folder / "notes.txt"
    f.write_text("Bedienungsanleitung Kaffeemaschine")
    ts = datetime(2024, 5, 6, 12).timestamp()
    os.utime(f, (ts, ts))
    answers["Bedienungsanleitung"] = answer(area="manuals", type="Anleitung", party="Kaffeemaschine")
    rename.scan(cfg, "docs")
    (p,) = rename.proposals(cfg.root)
    assert p["new"].startswith("2024-05-06_manuals_anleitung") and p["date_source"] == "file"


def test_already_named_files_are_skipped(cfg, setup):
    folder, answers = setup
    (folder / "2026-01-02_finance_rechnung_vodafone.txt").write_text("Vodafone Rechnung")
    out = rename.scan(cfg, "docs")
    assert out["proposed"] == 0 and rename.proposals(cfg.root) == []


def test_extra_does_not_repeat_the_party():
    rules = {"generic_areas": {}, "max_length": 120}
    name, _ = rename.build_name(
        answer(date="2026-01-01", area="kitchen", type="Anleitung", party="DeLonghi", extra="DeLonghi Magnifica S"),
        ".md",
        date(2026, 1, 1),
        rules,
    )
    assert name == "2026-01-01_kitchen_anleitung_delonghi_magnifica-s.md"


def test_a_tax_notice_called_bescheid_keeps_its_type(cfg, setup):
    folder, answers = setup
    (folder / "IMG_1.txt").write_text("Finanzamt Bescheid 2024")
    answers["Finanzamt Bescheid"] = answer(date="2025-06-02", area="finance", type="Bescheid", party="Finanzamt")
    rename.scan(cfg, "docs")
    (p,) = rename.proposals(cfg.root)
    assert p["new"] == "2025-06-02_finance_bescheid_finanzamt.txt"


def test_name_is_at_most_120_characters():
    rules = {"generic_areas": {}, "max_length": 120}
    name, _ = rename.build_name(
        answer(date="2026-01-01", area="work", type="Bewerbung", party="x" * 80, extra="y" * 80),
        ".docx",
        date(2026, 1, 1),
        rules,
    )
    assert len(name) <= 120 and name.endswith(".docx") and name.startswith("2026-01-01_work_bewerbung_")


def test_scan_never_leaves_its_root(cfg, setup, tmp_path_factory):
    folder, answers = setup
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("Steuerbescheid 2025")
    try:
        os.symlink(outside / "secret.txt", folder / "link.txt")
        os.symlink(outside, folder / "linkdir", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need extra rights on this Windows account")
    out = rename.scan(cfg, "docs")
    assert out["proposed"] == 0 and rename.proposals(cfg.root) == []


def test_unknown_root_is_refused(cfg, setup):
    with pytest.raises(rename.RenameError):
        rename.scan(cfg, "not-configured")


def test_scan_changes_no_file(cfg, setup):
    folder, answers = setup
    (folder / "a.txt").write_text("Telekom Rechnung")
    (folder / "sub").mkdir()
    (folder / "sub" / "b.txt").write_text("Telekom Rechnung zwei")
    answers["Telekom Rechnung"] = answer(date="2026-03-14", area="finance", type="Rechnung", party="Telekom")
    before = sorted((str(p), p.stat().st_mtime_ns) for p in folder.rglob("*"))
    out = rename.scan(cfg, "docs")
    assert out["proposed"] == 2
    assert sorted((str(p), p.stat().st_mtime_ns) for p in folder.rglob("*")) == before


def test_second_scan_does_not_duplicate_pending_proposals(cfg, setup):
    folder, answers = setup
    (folder / "a.txt").write_text("Telekom Rechnung")
    answers["Telekom Rechnung"] = answer(date="2026-03-14", area="finance", type="Rechnung", party="Telekom")
    rename.scan(cfg, "docs")
    rename.scan(cfg, "docs")
    assert len(rename.proposals(cfg.root)) == 1
