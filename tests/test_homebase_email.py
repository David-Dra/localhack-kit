"""apps/homebase/skills/email.py: local mailbox tools, tiny fixtures in tmp_path, no network."""

import importlib.util
import mailbox
from email.message import EmailMessage
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def em(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_email", ROOT / "apps/homebase/skills/email.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    (tmp_path / "mail").mkdir()
    return mod


def _msg(subject, body, sender="Ana <ana@example.org>", date="Mon, 07 Dec 2026 09:00:00 +0100", **headers):
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "me@home.local"
    m["Subject"] = subject
    m["Date"] = date
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    m.set_content(body)
    return m


def _put(tmp_path, stem, msg):
    (tmp_path / "mail" / f"{stem}.eml").write_bytes(msg.as_bytes())


def test_module_shape(em):
    assert em.GROUP == "email"
    names = {f.__name__ for f in em.TOOLS}
    assert {"search_email", "read_email", "draft_reply", "import_mailbox", "thread"} <= names
    for f in em.TOOLS:
        assert f.__doc__, f.__name__


def test_search_read_and_unread(em, tmp_path):
    _put(tmp_path, "a", _msg("Lunch Friday", "Shall we meet?"))
    _put(
        tmp_path, "b", _msg("Invoice", "Your bill", sender="Shop <bill@shop.test>", date="Tue, 01 Dec 2026 9:00 +0100")
    )
    assert "a |" in em.search_email(query="lunch")
    assert "b |" in em.search_email(sender="shop") and "a |" not in em.search_email(sender="shop")
    assert "b |" not in em.search_email(since="2026-12-05")
    assert em.search_email(query="nothing-here") == "No emails match."
    assert "2 unread" in em.list_unread()
    out = em.read_email("a")
    assert "Subject: Lunch Friday" in out and "Shall we meet?" in out
    assert "1 unread" in em.list_unread()
    assert "2 emails, 1 unread" in em.inbox_overview()


def test_bad_ids_and_paths(em):
    for bad in ["../x", "", ".read"]:
        with pytest.raises(ValueError):
            em.read_email(bad)
    with pytest.raises(ValueError):
        em.import_mailbox("../outside.mbox")
    with pytest.raises(ValueError):
        em.import_mailbox("/etc/passwd")


def test_thread_follows_in_reply_to(em, tmp_path):
    _put(tmp_path, "t1", _msg("Plan", "first", Message_ID="<1@x>"))
    _put(
        tmp_path,
        "t2",
        _msg("Re: Plan", "second", date="Tue, 08 Dec 2026 9:00 +0100", Message_ID="<2@x>", In_Reply_To="<1@x>"),
    )
    _put(
        tmp_path,
        "t3",
        _msg("Re: Plan", "third", date="Wed, 09 Dec 2026 9:00 +0100", Message_ID="<3@x>", In_Reply_To="<2@x>"),
    )
    _put(tmp_path, "other", _msg("Other", "unrelated", Message_ID="<9@x>"))
    out = em.thread("t3")
    assert "Thread of 3" in out and "other" not in out
    assert out.index("t1 |") < out.index("t2 |") < out.index("t3 |")


def test_draft_reply_writes_eml_never_sends(em, tmp_path):
    _put(tmp_path, "a", _msg("Lunch", "Shall we?", Message_ID="<1@x>"))
    out = em.draft_reply("a", "Yes, 12:30 works.")
    assert "not sent" in out
    drafts = list((tmp_path / "outbox/drafts").glob("*.eml"))
    assert len(drafts) == 1
    text = drafts[0].read_text()
    assert "Re: Lunch" in text and "In-Reply-To: <1@x>" in text and "12:30" in text
    em.draft_reply("a", "second draft")
    assert len(list((tmp_path / "outbox/drafts").glob("*.eml"))) == 2


def test_extract_todos(em, tmp_path):
    body = (
        "Hi,\nPlease send the signed form by Friday.\nTODO: book the venue\n"
        "- [ ] pay the deposit\n> please ignore quoted\nThanks"
    )
    _put(tmp_path, "a", _msg("Tasks", body))
    out = em.extract_todos("a")
    assert "Please send the signed form by Friday | due: Friday" in out
    assert "- [ ] book the venue" in out and "- [ ] pay the deposit" in out
    assert "quoted" not in out
    _put(tmp_path, "b", _msg("Hi", "Just saying hello."))
    assert "No to-dos" in em.extract_todos("b")


def test_newsletters_and_unsubscribe(em, tmp_path):
    _put(
        tmp_path,
        "n1",
        _msg(
            "Weekly",
            "news",
            sender="News <n@list.test>",
            List_Unsubscribe="<mailto:leave@list.test?subject=unsub>, <https://list.test/u>",
        ),
    )
    _put(tmp_path, "n2", _msg("Deals", "deals", sender="Deals <d@shop.test>", List_Unsubscribe="<https://shop.test/u>"))
    _put(tmp_path, "a", _msg("Hi", "hello"))
    out = em.find_newsletters()
    assert "2 newsletter sender(s)" in out and "News" in out
    out = em.draft_unsubscribe("n1")
    assert "not sent" in out and "leave@list.test" in out
    assert "To: leave@list.test" in next((tmp_path / "outbox/drafts").glob("*.eml")).read_text()
    assert "https://shop.test/u" in em.draft_unsubscribe("n2")
    with pytest.raises(ValueError):
        em.draft_unsubscribe("a")


def test_save_attachments(em, tmp_path):
    m = _msg("Doc", "see attached")
    m.add_attachment(b"%PDF-1 hello", maintype="application", subtype="pdf", filename="../../evil.pdf")
    _put(tmp_path, "a", m)
    out = em.save_attachments("a")
    assert "Saved 1" in out
    saved = tmp_path / "docs/attachments/a/evil.pdf"
    assert saved.read_bytes() == b"%PDF-1 hello"
    _put(tmp_path, "b", _msg("Plain", "none"))
    assert "no attachments" in em.save_attachments("b")


def test_import_mbox_and_eml_dedupes(em, tmp_path):
    (tmp_path / "imports").mkdir()
    box = mailbox.mbox(str(tmp_path / "imports/export.mbox"))
    box.add(_msg("One", "1", Message_ID="<i1@x>"))
    box.add(_msg("Two", "2", Message_ID="<i2@x>"))
    box.close()
    assert "Imported 2" in em.import_mailbox("imports/export.mbox")
    assert "Imported 0" in em.import_mailbox("imports/export.mbox")
    (tmp_path / "imports/one.eml").write_bytes(_msg("Three", "3", Message_ID="<i3@x>").as_bytes())
    assert "Imported 1" in em.import_mailbox("imports/one.eml")
    assert len(list((tmp_path / "mail").glob("*.eml"))) == 3
    assert "One" in em.search_email(query="1")
