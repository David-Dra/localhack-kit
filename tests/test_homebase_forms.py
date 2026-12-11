"""homebase forms skill: profile, text forms and a tiny PDF form built in the test."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def forms(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_forms", ROOT / "apps/homebase/skills/forms.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    return mod


def test_profile_roundtrip(forms, tmp_path):
    assert "empty" in forms.get_profile()
    assert forms.update_profile("Full Name", "Ada Lovelace") == "saved name"
    forms.update_profile("IBAN", "DE00 1234")
    out = forms.get_profile()
    assert "name: Ada Lovelace" in out and "iban: DE00 1234" in out
    assert (tmp_path / "profile.yaml").is_file()
    with pytest.raises(ValueError):
        forms.update_profile("shoe size", "42")


def test_text_form(forms, tmp_path):
    (tmp_path / "form.md").write_text("# Signup\nName: ____\nField: Email\nEmployer: _____\nDone.\n")
    forms.update_profile("name", "Ada")
    forms.update_profile("email", "ada@example.org")
    assert forms.list_form_fields("form.md").splitlines() == ["Name", "Email", "Employer"]
    assert forms.missing_fields("form.md") == "missing: Employer"
    res = forms.fill_form("form.md")
    assert "filled: Name, Email" in res and "missing: Employer" in res
    text = (tmp_path / "out/form_filled.md").read_text()
    assert "Name: Ada" in text and "Email: ada@example.org" in text and "Employer: _____" in text


def test_paths_stay_in_sandbox(forms):
    with pytest.raises(ValueError):
        forms.list_form_fields("../etc/passwd")
    with pytest.raises(ValueError):
        forms.fill_form("/etc/passwd")


def _make_pdf_form(path: Path, names: list[str]) -> None:
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

    w = PdfWriter()
    page = w.add_blank_page(300, 300)
    annots = ArrayObject()
    for i, n in enumerate(names):
        field = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Tx"),
                NameObject("/T"): TextStringObject(n),
                NameObject("/V"): TextStringObject(""),
                NameObject("/Rect"): ArrayObject(
                    [NumberObject(10), NumberObject(10 + 30 * i), NumberObject(200), NumberObject(30 + 30 * i)]
                ),
                NameObject("/DA"): TextStringObject("/Helv 10 Tf 0 g"),
            }
        )
        annots.append(w._add_object(field))
    page[NameObject("/Annots")] = annots
    w._root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/Fields"): ArrayObject(list(annots))})
    with path.open("wb") as f:
        w.write(f)


def test_pdf_form(forms, tmp_path):
    from pypdf import PdfReader

    _make_pdf_form(tmp_path / "tax.pdf", ["full_name", "iban", "salary"])
    forms.update_profile("name", "Ada")
    forms.update_profile("iban", "DE00 1234")
    assert forms.list_form_fields("tax.pdf").splitlines() == ["full_name", "iban", "salary"]
    assert forms.missing_fields("tax.pdf") == "missing: salary"
    res = forms.fill_form("tax.pdf")
    assert "filled: full_name, iban" in res and "missing: salary" in res
    fields = PdfReader(tmp_path / "out/tax_filled.pdf").get_fields()
    assert fields["full_name"]["/V"] == "Ada" and fields["iban"]["/V"] == "DE00 1234"
