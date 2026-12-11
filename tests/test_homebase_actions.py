"""apps/homebase/skills/intake.py: action cards carry args that fit the real tools, and run_action runs them."""

import importlib.util
import inspect
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "apps/homebase/samples"
INVOICE = "05-electricity-invoice"
NEWSLETTER = "10-newsletter-gadgets"


@pytest.fixture
def intake(tmp_path, monkeypatch, cfg):
    spec = importlib.util.spec_from_file_location("homebase_intake_actions", ROOT / "apps/homebase/skills/intake.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    box = tmp_path / "sandbox"
    (box / "inbox").mkdir(parents=True)
    (box / "mail").mkdir()
    (box / "docs").mkdir()
    for name in (INVOICE, NEWSLETTER):
        shutil.copy(SAMPLES / "mail" / f"{name}.eml", box / "mail" / f"{name}.eml")
    monkeypatch.setattr(mod, "SANDBOX", box)
    monkeypatch.setattr(mod, "_cfg", lambda: cfg)
    for skill in mod._skill_modules().values():
        if hasattr(skill, "SANDBOX"):
            monkeypatch.setattr(skill, "SANDBOX", box)
    return mod


def _info(kind: str) -> dict:
    return {"type": kind, "title": f"A {kind}", "summary": "", "deadline": "2026-12-24"}


def test_every_action_table_tool_exists(intake):
    names = {tool for actions in intake.ACTIONS.values() for _, tool in actions}
    for name in names:
        assert callable(intake._find_tool(name)), name


@pytest.mark.parametrize("source,path", [("mail", f"mail/{INVOICE}.eml"), ("inbox", "inbox/letter.txt")])
def test_card_args_bind_to_tool_signatures(intake, source, path):
    (intake.SANDBOX / "inbox" / "letter.txt").write_text("Dear Sam, please reply by 2026-12-24. Regards")
    item = {"id": "x1", "source": source, "path": path}
    checked = set()
    for kind in intake.ACTIONS:
        card = intake._card(item, _info(kind))
        assert [a["tool"] for a in card["actions"]] == [t for _, t in intake.ACTIONS[kind]]
        for action in card["actions"]:
            fn = intake._find_tool(action["tool"])
            inspect.signature(fn).bind(**action["args"])  # raises TypeError on a wrong name or a missing arg
            checked.add(action["tool"])
    assert checked == {tool for actions in intake.ACTIONS.values() for _, tool in actions}


def test_mail_card_args(intake):
    item = {"id": "x1", "source": "mail", "path": f"mail/{INVOICE}.eml"}
    invoice = intake._card(item, _info("invoice"))["actions"]
    assert invoice[0]["args"] == {"source": INVOICE}
    qr = invoice[1]["args"]
    assert qr["iban"] == "DE89370400440532013000" and qr["amount"] == 74.36
    assert qr["payee"].startswith("Brightwater Energy")
    appt = intake._card(item, _info("appointment"))["actions"][1]["args"]
    assert appt == {"title": "A appointment", "with_email": "billing@brightwater-energy.example"}
    task = intake._card(item, _info("letter"))["actions"][1]["args"]
    assert task["text"] == "A letter" and task["due"] == "2026-12-24"


def test_run_action_end_to_end(intake, monkeypatch):
    kinds = {f"mail/{INVOICE}.eml": "invoice", f"mail/{NEWSLETTER}.eml": "newsletter"}
    monkeypatch.setattr(intake, "classify_item", lambda path: _info(kinds[path]))
    cards = {c["type"]: c for c in intake.process_inbox()}
    assert set(cards) == {"invoice", "newsletter"}

    read = intake.run_action(cards["invoice"]["id"], 0)
    assert read["status"] == "done", read
    assert "DE89370400440532013000" in read["result"]
    qr = intake.run_action(cards["invoice"]["id"], 1)
    assert qr["status"] == "done", qr
    assert list((intake.SANDBOX / "outbox").glob("pay-*.png"))

    unsub = intake.run_action(cards["newsletter"]["id"], 0)
    assert unsub["status"] == "done", unsub

    saved = {c["id"]: c for c in intake.feed(10)}
    inv_actions = saved[cards["invoice"]["id"]]["actions"]
    assert [a["status"] for a in inv_actions] == ["done", "done"]
    assert inv_actions[1]["result"].startswith("saved outbox/pay-")
    assert saved[cards["newsletter"]["id"]]["actions"][0]["status"] == "done"
    assert len((intake.SANDBOX / "feed.jsonl").read_text().splitlines()) == 2


def test_run_action_records_failure(intake):
    card = {"id": "c1", "actions": [{"label": "Book", "tool": "quarantine_email", "args": {"id": "nope"}}]}
    card["actions"].append({"label": "Bad", "tool": "draft_unsubscribe", "args": {"email_id": INVOICE}})
    (intake.SANDBOX / "feed.jsonl").write_text(json.dumps(card) + "\n")
    assert intake.run_action("c1", 1)["status"] == "failed"
    saved = intake.feed(1)[0]["actions"][1]
    assert saved["status"] == "failed" and "List-Unsubscribe" in saved["result"]
    with pytest.raises(ValueError):
        intake.run_action("c1", 5)
    with pytest.raises(ValueError):
        intake.run_action("missing", 0)


def test_run_action_never_runs_act_or_blocked_tools(intake):
    card = {"id": "c2", "actions": [{"label": "Quarantine", "tool": "quarantine_email", "args": {"id": INVOICE}}]}
    card["actions"].append({"label": "Pay", "tool": "pay_now", "args": {"invoice": INVOICE}})
    (intake.SANDBOX / "feed.jsonl").write_text(json.dumps(card) + "\n")
    held = intake.run_action("c2", 0)
    assert held["status"] == "needs_approval" and "call quarantine_email itself" in held["result"]
    assert (intake.SANDBOX / "mail" / f"{INVOICE}.eml").is_file()
    assert intake.run_action("c2", 1)["status"] == "refused"
