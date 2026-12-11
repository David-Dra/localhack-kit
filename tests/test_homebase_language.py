import importlib.util
import json

import httpx
import pytest

from conftest import chat_completion
from kit.config import ROOT, load_config

_spec = importlib.util.spec_from_file_location(
    "homebase_language", ROOT / "apps" / "homebase" / "skills" / "language.py"
)
language = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(language)

EML = """From: Finanzamt <post@finanzamt.example>
To: me@example.com
Subject: Steuerbescheid 2025
Date: Mon, 7 Dec 2026 09:00:00 +0100
Content-Type: text/plain; charset=utf-8

Bitte zahlen Sie 120 EUR bis zum 31.12.2026.
"""


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    (tmp_path / "mail").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "mail" / "tax-1.eml").write_text(EML, encoding="utf-8")
    (tmp_path / "docs" / "lease.txt").write_text("The rent rises to 900 EUR from March.", encoding="utf-8")
    monkeypatch.setattr(language, "SANDBOX", tmp_path)
    monkeypatch.setattr(language, "_cfg", load_config())
    return tmp_path


@pytest.fixture
def fake(lemonade):
    def install(reply="ok"):
        return lemonade(lambda request: httpx.Response(200, json=chat_completion(reply)))

    return install


def _prompt(request) -> str:
    return json.loads(request.content)["messages"][0]["content"]


def test_module_shape():
    assert language.GROUP == "language"
    names = [t.__name__ for t in language.TOOLS]
    assert names == ["translate", "explain_simply", "summarize", "rewrite", "detect_language"]
    for tool in language.TOOLS:
        assert "Args:" in tool.__doc__


def test_load_source_email_doc_and_text(sandbox):
    mail = language.load_source("tax-1")
    assert "Subject: Steuerbescheid 2025" in mail and "120 EUR" in mail
    assert language.load_source("tax-1.eml") == mail
    assert "900 EUR" in language.load_source("lease.txt")
    assert "900 EUR" in language.load_source("docs/lease.txt")
    assert language.load_source("just some words") == "just some words"


def test_load_source_stays_in_sandbox(sandbox, tmp_path):
    secret = tmp_path.parent / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    assert language.load_source("../../secret.txt") == "../../secret.txt"
    with pytest.raises(ValueError):
        language.load_source("  ")


def test_translate_sends_source_and_language(sandbox, fake):
    seen = fake("Please pay 120 EUR by 31.12.2026.")
    assert language.translate("tax-1", "English") == "Please pay 120 EUR by 31.12.2026."
    prompt = _prompt(seen[0])
    assert "into English" in prompt and "Bitte zahlen Sie 120 EUR" in prompt
    with pytest.raises(ValueError):
        language.translate("tax-1", "")


def test_explain_simply(sandbox, fake):
    seen = fake("**What you must do:** pay")
    assert "pay" in language.explain_simply("tax-1")
    prompt = _prompt(seen[0])
    assert "What you must do" in prompt and "By when" in prompt and "31.12.2026" in prompt


def test_summarize_length(sandbox, fake):
    seen = fake("Rent goes up.")
    assert language.summarize("docs/lease.txt", "long") == "Rent goes up."
    assert "Length: long" in _prompt(seen[0]) and "900 EUR" in _prompt(seen[0])
    with pytest.raises(ValueError, match="length"):
        language.summarize("lease.txt", "huge")


def test_rewrite_tone(sandbox, fake):
    seen = fake("Dear Sir, kindly fix the heater.")
    assert language.rewrite("fix the heater now", "Formal").startswith("Dear Sir")
    assert "in a formal tone" in _prompt(seen[0])
    with pytest.raises(ValueError, match="tone"):
        language.rewrite("hi", "angry")
    with pytest.raises(ValueError):
        language.rewrite("", "polite")


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Bitte zahlen Sie den Betrag bis zum Ende des Monats, sonst wird die Mahnung teurer.", "German"),
        ("Please pay the amount by the end of the month, and keep this letter for your records.", "English"),
        ("Nous vous prions de payer le montant avant la fin du mois pour éviter des frais.", "French"),
        ("Le rogamos que pague el importe antes del final del mes para evitar los recargos.", "Spanish"),
    ],
)
def test_detect_language(text, lang):
    assert language.detect_language(text).startswith(lang)


def test_detect_language_unknown_and_empty():
    assert language.detect_language("xyzzy plugh").startswith("unknown")
    with pytest.raises(ValueError):
        language.detect_language("123 456")
