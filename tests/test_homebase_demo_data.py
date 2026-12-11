"""scripts/homebase_demo_data.py: deterministic, matches the committed samples, every mail parses, IBANs check out."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "apps" / "homebase" / "samples"
IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?)\b")  # as in skills/money.py


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("homebase_demo_data", ROOT / "scripts" / "homebase_demo_data.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["homebase_demo_data"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def outputs(gen, tmp_path_factory):
    a, b = tmp_path_factory.mktemp("gen_a"), tmp_path_factory.mktemp("gen_b")
    gen.generate(a)
    gen.generate(b)
    return a, b


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_generator_is_deterministic(outputs):
    a, b = (_files(d) for d in outputs)
    assert len(a) > 160
    assert a.keys() == b.keys()
    assert [k for k in a if a[k] != b[k]] == []


def test_committed_samples_are_the_generator_output(outputs):
    # PNG bytes depend on the Pillow/zlib build, so they are compared above (same machine) but not here
    gen_files = {k: v for k, v in _files(outputs[0]).items() if not k.endswith(".png")}
    stale = [k for k, v in gen_files.items() if (SAMPLES / k).read_bytes() != v]
    assert stale == [], f"re-run scripts/homebase_demo_data.py: {stale}"
    pngs = [k for k in _files(outputs[0]) if k.endswith(".png")]
    assert all((SAMPLES / k).is_file() for k in pngs)


def _parse(raw: bytes):
    return BytesParser(policy=policy.default).parsebytes(raw)


def test_every_generated_mail_parses(gen, outputs):
    files = _files(outputs[0])
    emls = {k: v for k, v in files.items() if k.endswith(".eml")}
    assert sum(k.startswith("mail/") for k in emls) >= 120
    for name, raw in emls.items():
        msg = _parse(raw)
        for header in ("Date", "From", "To", "Subject", "Message-ID"):
            assert msg[header], f"{name}: missing {header}"
        assert msg["Date"].datetime.year == 2026, name
        assert msg.get_body(preferencelist=("plain",)).get_content().strip(), name
        addrs = re.findall(r"@([\w.-]+)", f"{msg['From']} {msg['To']} {msg.get('Reply-To', '')}")
        assert all(d.endswith(".example") for d in addrs), f"{name}: non-.example address {addrs}"
    ids = {_parse(v)["Message-ID"] for k, v in emls.items() if k.startswith("mail/")}
    assert len(ids) == sum(k.startswith("mail/") for k in emls), "Message-IDs must be unique"


def test_read_state_and_newsletters(outputs):
    root = outputs[0]
    read = set(json.loads((root / "mail" / ".read.json").read_text()))
    generated = {p.stem for p in (root / "mail").glob("*.eml")}
    old = {p.stem for p in (SAMPLES / "mail").glob("*.eml") if int(p.stem.split("-")[0]) < 40}
    assert read <= generated | old
    unread = (generated | old) - read
    assert 35 <= len(unread) <= 45 and "01-dentist-checkup" in unread
    news = [p for p in (root / "mail").glob("*.eml") if _parse(p.read_bytes())["List-Unsubscribe"]]
    assert len(news) >= 15


def test_every_iban_is_valid_except_the_red_flag(gen, outputs):
    from pypdf import PdfReader

    texts: dict[str, str] = {}
    for p in sorted(outputs[0].rglob("*")):
        rel = p.relative_to(outputs[0]).as_posix()
        if p.suffix == ".eml":
            msg = _parse(p.read_bytes())
            texts[rel] = "\n".join(part.get_content() for part in msg.walk() if part.get_content_maintype() == "text")
        elif p.suffix == ".pdf":
            texts[rel] = "\n".join(page.extract_text() for page in PdfReader(p).pages)
        elif p.suffix in (".md", ".txt", ".csv", ".vcf", ".ics"):
            texts[rel] = p.read_text(encoding="utf-8")
    found = {rel: [m.group(1) for m in IBAN_RE.finditer(t.upper())] for rel, t in texts.items()}
    assert sum(len(v) for v in found.values()) >= 15
    bad = {rel: [i for i in ibans if not gen.iban_ok(i)] for rel, ibans in found.items()}
    bad = {rel: v for rel, v in bad.items() if v}
    red_flag = next(k for k in found if k.endswith(f"-{gen.RED_FLAG_MAIL}.eml"))
    assert bad == {red_flag: [gen.RED_FLAG_IBAN]}


def test_calendar_and_contacts_keep_the_originals(outputs):
    ics = (outputs[0] / "calendar.ics").read_text()
    assert ics.count("BEGIN:VEVENT") == ics.count("END:VEVENT") >= 40
    assert "UID:e01@homebase.example" in ics and ics.count("UID:demo-") == 25
    assert "DTSTART;TZID=Europe/Berlin:20261212T093000" in ics  # an event tomorrow
    vcf = (outputs[0] / "contacts.vcf").read_text()
    assert vcf.count("BEGIN:VCARD") == vcf.count("END:VCARD") >= 30 and "FN:Leo Martins" in vcf
