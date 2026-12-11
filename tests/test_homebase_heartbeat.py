"""apps/homebase/heartbeat.py: proactive checks over the demo data, deduplicated notifications, the daily briefing."""

import importlib.util
import json
import shutil
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from tests.conftest import chat_completion

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "apps/homebase/samples"
NOW = datetime(2026, 12, 11, 7, 30)  # "today" in the demo data
SKILLS = ("intake", "money", "calendar", "home", "health", "security", "tasks", "documents")


@pytest.fixture
def hb(tmp_path, monkeypatch, cfg, lemonade):
    """heartbeat on a fresh copy of samples/, every skill module pointed at it, Lemonade down unless a test says so."""
    lemonade(lambda request: httpx.Response(503))
    spec = importlib.util.spec_from_file_location("homebase_heartbeat_test", ROOT / "apps/homebase/heartbeat.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    box = tmp_path / "sandbox"
    shutil.copytree(SAMPLES, box)
    monkeypatch.setattr(mod, "SANDBOX", box)
    monkeypatch.setattr(mod, "_cfg", lambda: cfg)
    intake = mod._skill("intake")
    monkeypatch.setattr(intake, "_cfg", lambda: cfg)
    modules = {name: mod._skill(name) for name in SKILLS} | intake._skill_modules()
    for skill in modules.values():
        if hasattr(skill, "SANDBOX"):
            monkeypatch.setattr(skill, "SANDBOX", box)
    monkeypatch.setattr(mod._skill("health"), "_today", lambda: NOW.date())
    return mod


def _kinds(items: list[dict]) -> set[str]:
    return {n["kind"] for n in items}


def test_run_check_finds_the_demo_beats_and_dedups(hb):
    first = hb.run_check(NOW)
    assert {"new_item", "deadline", "bill", "quiet_thread", "return", "checkup", "scam"} <= _kinds(first)
    assert _kinds(first) <= set(hb.KINDS)
    assert len({n["id"] for n in first}) == len({n["key"] for n in first}) == len(first)
    for n in first:
        assert set(n) == {"id", "key", "kind", "title", "body", "when", "source", "created", "acked", "priority"}
        assert n["acked"] is False and n["priority"] in ("high", "normal")
    by_source = {(n["kind"], n["source"]) for n in first}
    assert ("bill", "mail/05-electricity-invoice.eml") in by_source  # EUR 74.36 due 18 Dec
    assert ("scam", "mail/13-phishing-bank.eml") in by_source
    assert ("return", "mail/18-parcel-return.eml") in by_source  # until 17 Dec
    assert ("deadline", "mail/04-landlord-rent-3.eml") in by_source  # confirm by 12 Dec
    quiet = [n for n in first if n["kind"] == "quiet_thread"]
    # owed replies more than 5 and at most 14 days old: the landlord (3 Dec), Ines, Grace, Marco. Ana (5 Dec 10:30)
    # has waited 5 days 21 hours, not yet more than 5; older unanswered threads are history.
    assert {n["source"] for n in quiet} == {
        "mail/25-landlord-calc.eml",
        "mail/108-ines-workshop-dates.eml",
        "mail/111-grace-christmas-reply.eml",
        "mail/120-marco-airport-pickup.eml",
    }
    stored = (hb.SANDBOX / "notifications.jsonl").read_text().splitlines()
    assert len(stored) == len(first)

    assert hb.run_check(NOW) == []  # nothing new the second time
    assert len((hb.SANDBOX / "notifications.jsonl").read_text().splitlines()) == len(first)


def test_new_mail_after_a_check_is_the_only_new_notification(hb):
    hb.run_check(NOW, use_model=False)
    (hb.SANDBOX / "inbox").mkdir(exist_ok=True)
    (hb.SANDBOX / "inbox" / "letter.txt").write_text("Dear Sam, please send the signed form. Regards, Clara")
    fresh = hb.run_check(NOW, use_model=False)
    assert [(n["kind"], n["source"]) for n in fresh] == [("new_item", "inbox/letter.txt")]


def test_calendar_conflict_wrong_day_and_tomorrow(hb):
    cal = hb._skill("calendar")
    events = cal._load()
    events.append(
        cal.Event(
            uid="dentist-x",
            summary="Dentist",
            start=datetime(2026, 12, 14, 10, 15, tzinfo=cal.TZ),
            end=datetime(2026, 12, 14, 11, 0, tzinfo=cal.TZ),
        )
    )
    events.append(  # 18 Dec 2026 is a Friday
        cal.Event(
            uid="drinks-x",
            summary="Thursday drinks",
            start=datetime(2026, 12, 18, 19, 0, tzinfo=cal.TZ),
            end=datetime(2026, 12, 18, 21, 0, tzinfo=cal.TZ),
        )
    )
    cal._save(events)
    found = hb.run_check(datetime(2026, 12, 13, 18, 0), use_model=False)
    conflicts = [n for n in found if n["kind"] == "conflict"]
    overlap = [n for n in conflicts if "1:1 with Jonas" in n["body"] and "Dentist" in n["body"]]
    assert len(overlap) == 1 and overlap[0]["priority"] == "high"
    assert any("Thursday drinks" in n["title"] and "Friday" in n["body"] for n in conflicts)
    tomorrow = {n["title"] for n in found if n["kind"] == "event"}
    assert {"1:1 with Jonas", "Dentist", "Roadmap workshop"} <= tomorrow  # Monday 14 Dec


def test_a_draft_reply_ends_the_quiet_thread(hb):
    calc = (hb.SANDBOX / "mail" / "25-landlord-calc.eml").read_text()
    mid = next(ln.split(":", 1)[1].strip() for ln in calc.splitlines() if ln.lower().startswith("message-id:"))
    drafts = hb.SANDBOX / "outbox" / "drafts"
    drafts.mkdir(parents=True)
    (drafts / "re-rent.eml").write_text(
        f"To: h.vogel@vogel-immobilien.example\nIn-Reply-To: {mid}\n\nWednesday works.\n"
    )
    quiet = {n["source"] for n in hb.run_check(NOW, use_model=False) if n["kind"] == "quiet_thread"}
    assert quiet and "mail/25-landlord-calc.eml" not in quiet  # the other owed replies still wait


def test_notifications_and_ack(hb):
    first = hb.run_check(NOW, use_model=False)
    listed = hb.notifications(limit=500)
    assert {n["id"] for n in listed} == {n["id"] for n in first}
    assert len(hb.notifications(limit=3)) == 3
    target = first[0]["id"]
    assert hb.ack(target)["acked"] is True
    assert target not in {n["id"] for n in hb.notifications(limit=500)}
    acked = [n for n in hb.notifications(limit=500, include_acked=True) if n["id"] == target]
    assert acked and acked[0]["acked"] is True
    with pytest.raises(LookupError):  # the ack route turns a LookupError into 404 (kit/server.py)
        hb.ack("nope")


def test_briefing_falls_back_to_full_template_with_one_mailbox_scan(hb, monkeypatch, lemonade):
    seen = lemonade(lambda request: httpx.Response(503))
    load_mail = Mock(wraps=hb._mails)
    monkeypatch.setattr(hb, "_mails", load_mail)
    b = hb.briefing("2026-12-11", now=NOW)
    assert any(request.url.path.endswith("/chat/completions") for request in seen)
    load_mail.assert_called_once_with()
    assert b["date"] == "2026-12-11" and b["greeting"] == "Good morning, Sam."
    assert [s["title"] for s in b["sections"]] == ["Today", "Waiting on you", "Coming up", "Watch out"]
    for s in b["sections"]:
        assert s["items"], f"{s['title']} is empty"
        for it in s["items"]:
            assert set(it) == {"text", "source", "when", "priority"}
    assert "Hackathon kickoff" in b["sections"][0]["items"][0]["text"]
    assert b["summary_by"] == "template"
    assert b["summary"].startswith("Friday 11 December: 2 events")
    assert not (hb.SANDBOX / "notifications.jsonl").exists()  # the briefing only reads
    assert not (hb.SANDBOX / "feed.jsonl").exists()


def test_paid_own_and_reminded_bills_are_left_out(hb):
    found = hb._collect(hb._now(NOW), new_items=False, use_model=False)
    bills = {f["source"] for f in found if f["kind"] == "bill"}
    # HD-1109, FL-11-58840 and BW-2026-108207 are in the bank statement: paid.
    assert not bills & {"mail/72-hivedesk-invoice-nov.eml", "mail/76-fibrelane-invoice-nov.eml"}
    assert not any(s.startswith("mail/73-brightwater") for s in bills)
    assert not any(s.startswith("mail/82-") for s in bills)  # Sam's own invoice to a client
    # The chimney sweep's invoice and its reminder are one bill: the reminder, with the fee.
    chimney = [f for f in found if f["kind"] == "bill" and "HK-2026-311" in f["title"] + f["body"]]
    assert [f["source"] for f in chimney] == ["mail/134-chimney-reminder.eml"]
    assert {"mail/136-glaserei-invoice.eml", "mail/05-electricity-invoice.eml"} <= bills  # still unpaid
    # The parking fine is a bill, not also a reply owed to the office.
    assert "mail/121-parking-ticket.eml" in bills
    assert not [f for f in found if f["kind"] == "quiet_thread" and f["source"] == "mail/121-parking-ticket.eml"]


def test_unparseable_mail_does_not_stop_the_briefing(hb, monkeypatch):
    parser = hb.email.message_from_bytes
    broken = b"unparseable mail"
    (hb.SANDBOX / "mail" / "broken.eml").write_bytes(broken)

    def parse(data, **kwargs):
        if data == broken:
            raise RecursionError("mail parser exhausted its recursion limit")
        return parser(data, **kwargs)

    monkeypatch.setattr(hb.email, "message_from_bytes", parse)
    monkeypatch.setattr(hb, "BRIEF_MAX", 100)
    briefing = hb.briefing(now=NOW, use_model=False)
    assert "Hackathon kickoff" in briefing["sections"][0]["items"][0]["text"]
    assert any(item["source"] == "mail/05-electricity-invoice.eml" for item in briefing["sections"][1]["items"])


def test_one_window_per_order_product_and_deadline(hb):
    found = hb._collect(hb._now(NOW), new_items=False, use_model=False)
    returns = [f["title"] for f in found if f["kind"] == "return"]
    assert sum("ELK-552190" in t for t in returns) == 1 and sum("KK-30981" in t for t in returns) == 1
    assert len([f for f in found if f["kind"] == "warranty" and f["when"] == "2026-12-20"]) == 1  # the vacuum
    # "Please return the signed permission slip" is a deadline, not a return window, and said once.
    assert not [f for f in found if f["kind"] == "return" and "planetarium" in f["source"]]
    slip = [f for f in found if f["kind"] == "deadline" and "planetarium" in f["title"].lower()]
    assert len(slip) == 1


def test_briefing_is_short_and_most_pressing_first(hb):
    b = hb.briefing("2026-12-11", now=NOW, use_model=False)
    today, waiting, coming, watch = b["sections"]
    assert today["more"] == 0
    for s in (waiting, coming, watch):
        assert len(s["items"]) <= hb.BRIEF_MAX
    assert waiting["more"] > 0 and coming["more"] > 0
    assert waiting["items"][0]["priority"] == "high"
    assert not any("overdue" in it["text"] for it in waiting["items"])  # check-ups wait behind bills and replies
    assert coming["items"][0]["source"] != "calendar"  # a closing return window before plain events
    total = len(waiting["items"]) + waiting["more"]
    assert f"{total} things waiting on you" in b["summary"]


def test_briefing_summary_from_the_model(hb, lemonade):
    seen = lemonade(
        lambda request: httpx.Response(200, json=chat_completion("  A busy Friday: two hackathon blocks.  "))
    )
    b = hb.briefing("2026-12-11", now=NOW)
    assert b["summary"] == "A busy Friday: two hackathon blocks." and b["summary_by"] == "model"
    prompt = json.loads(seen[0].content)["messages"][0]["content"]
    assert "Friday 11 December 2026" in prompt and "Hackathon kickoff" in prompt and "{{" not in prompt


def test_briefing_for_another_day(hb):
    b = hb.briefing("2026-12-14", now=NOW, use_model=False)
    today = [it["text"] for it in b["sections"][0]["items"]]
    assert any("Doctor" in t for t in today) and len(today) == 5  # calendar.ics has 5 events on Mon 14 Dec
    assert date.fromisoformat(b["date"]).weekday() == 0


def test_mails_are_parsed_once_and_again_when_they_change(hb):
    path = hb.SANDBOX / "mail" / "01-dentist-checkup.eml"
    first = dict(hb._mails())[path]
    assert dict(hb._mails())[path] is first  # same file version: the parsed mail is reused
    assert "check-up" in hb._body(first)
    raw = path.read_bytes().replace(b"Time for your yearly check-up", b"Your appointment moved")
    path.write_bytes(raw.replace(b"Dear Sam Rivera,", b"Dear Sam Rivera, the date moved to Monday."))
    again = dict(hb._mails())[path]
    assert again is not first and again["Subject"] == "Your appointment moved"
    assert "moved to Monday" in hb._body(again)
