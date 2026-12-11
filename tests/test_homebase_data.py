"""The Homebase demo data parses: mail, calendar and contacts."""

from email import policy
from email.parser import BytesParser
from pathlib import Path

SAMPLES = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "samples"


def test_every_eml_parses_with_required_headers():
    mails = sorted((SAMPLES / "mail").glob("*.eml"))
    assert len(mails) >= 30
    for path in mails:
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        for header in ("Date", "From", "To", "Subject", "Message-ID"):
            assert msg[header], f"{path.name}: missing {header}"
        assert msg["Date"].datetime is not None, path.name
        assert msg.get_body(preferencelist=("plain",)).get_content().strip(), path.name


def test_calendar_has_events():
    ics = (SAMPLES / "calendar.ics").read_text()
    assert ics.startswith("BEGIN:VCALENDAR")
    assert ics.count("BEGIN:VEVENT") == ics.count("END:VEVENT") >= 15


def test_contacts_have_vcards():
    vcf = (SAMPLES / "contacts.vcf").read_text()
    assert vcf.count("BEGIN:VCARD") == vcf.count("END:VCARD") >= 10


def test_docs_and_photos_exist():
    assert len(list((SAMPLES / "docs").glob("*.pdf"))) >= 2
    assert len(list((SAMPLES / "photos").glob("*.png"))) >= 3
