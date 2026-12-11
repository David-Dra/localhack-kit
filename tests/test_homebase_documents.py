"""apps/homebase/skills/documents.py: the document tools, run against a temporary sandbox."""

import importlib.util
from pathlib import Path

import pytest

from kit.capabilities.agent import tool_schema

_PATH = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "documents.py"


@pytest.fixture
def docs(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_documents_test", _PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "mail").mkdir()
    return mod


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_group_and_schemas(docs):
    assert docs.GROUP == "documents"
    assert len(docs.TOOLS) == 7
    for fn in docs.TOOLS:
        schema = tool_schema(fn)["function"]
        assert schema["description"]
        for name, prop in schema["parameters"]["properties"].items():
            assert prop.get("description"), f"{fn.__name__}.{name} has no Args: doc"


def test_list_and_read(docs):
    _write(docs.SANDBOX, "docs/lease.txt", "Lease agreement\n" + "x" * 10000)
    assert "docs/lease.txt" in docs.list_documents("docs")
    out = docs.read_document("docs/lease.txt")
    assert out.startswith("<<untrusted from document docs/lease.txt>>\nLease agreement") and "truncated" in out
    assert out.endswith("<<end untrusted>>")
    assert docs.list_documents("nope") == "no folder nope"


def test_paths_stay_in_sandbox(docs):
    with pytest.raises(ValueError):
        docs.read_document("../secret.txt")
    with pytest.raises(ValueError):
        docs.read_document("/etc/passwd")


def test_search_docs_and_mail(docs):
    _write(docs.SANDBOX, "docs/a.txt", "The gym membership costs 30 euro.")
    _write(docs.SANDBOX, "mail/1.eml", "Subject: Gym\n\nYour gym membership renews soon.")
    out = docs.search_text("GYM MEMBERSHIP")
    assert "docs/a.txt" in out and "mail/1.eml" in out
    assert "no match" in docs.search_text("unicorn")


def test_file_document(docs):
    _write(docs.SANDBOX, "docs/scan.pdf", "fake")
    out = docs.file_document("docs/scan.pdf", "insurance", "2026-03-01 Policy Allianz")
    assert out.endswith("files/insurance/2026-03-01 Policy Allianz.pdf")
    assert not (docs.SANDBOX / "docs/scan.pdf").exists()
    _write(docs.SANDBOX, "docs/scan.pdf", "again")
    assert "(2).pdf" in docs.file_document("docs/scan.pdf", "insurance", "2026-03-01 Policy Allianz")
    _write(docs.SANDBOX, "docs/x.txt", "x")
    out = docs.file_document("docs/x.txt", "../../etc", "evil")
    assert (
        "files/" in out and (docs.SANDBOX / "files").resolve() in next((docs.SANDBOX / "files").rglob("*evil*")).parents
    )
    with pytest.raises(ValueError):
        docs.file_document("../outside.txt", "x", "y")


def test_find_deadlines(docs):
    _write(
        docs.SANDBOX,
        "docs/contract.txt",
        "Berlin, 1 March 2026\n\nPlease pay within 14 days. "
        "The contract renews automatically on 31.12.2026 unless cancelled. "
        "Notice period: 3 months.",
    )
    out = docs.find_deadlines("docs/contract.txt")
    assert "document date: 2026-03-01" in out
    assert "within 14 days -> 2026-03-15" in out
    assert "2026-12-31" in out and "renews" in out


def test_redact(docs):
    _write(
        docs.SANDBOX,
        "docs/form.txt",
        "Name: Max Muster\nEmail: max@example.com\nPhone: +49 30 1234567\n"
        "IBAN: DE89 3704 0044 0532 0130 00\nDate of birth: 12.05.1990\nPassport no: C01X00T47\nCity: Berlin\n",
    )
    out = docs.redact("docs/form.txt")
    assert "out/form.redacted.txt" in out
    red = (docs.SANDBOX / "out/form.redacted.txt").read_text()
    for secret in ("max@example.com", "1234567", "DE89", "1990", "C01X00T47"):
        assert secret not in red
    assert "Max Muster" in red and "Berlin" in red and "[REDACTED]" in red


def test_compare(docs):
    _write(docs.SANDBOX, "docs/v1.txt", "Rent: 900 euro\nPets: no\nTerm: 1 year\n")
    _write(docs.SANDBOX, "docs/v2.txt", "Rent: 950 euro\nPets: no\nTerm: 1 year\nParking: included\n")
    out = docs.compare_documents("docs/v1.txt", "docs/v2.txt")
    assert "- Rent: 900 euro" in out and "+ Rent: 950 euro" in out and "+ Parking: included" in out
    assert "Pets" not in out
    assert docs.compare_documents("docs/v1.txt", "docs/v1.txt") == "no differences"
