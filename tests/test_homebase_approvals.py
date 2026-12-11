"""Homebase risk tiers, approval gates and the action check (apps/homebase/approvals.py). Lemonade is faked."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from kit import activity
from kit.apps import AppSpec, RunRequest
from kit.capabilities import agent, run
from tests.conftest import chat_completion, make_app
from tests.test_agent import scripted, tool_call_reply

HOMEBASE = agent.ROOT / "apps" / "homebase"
ACT = {"send_email", "delete_email", "cancel_event", "quarantine_email", "delete_document"}

DRAFT = """From: me@example.com
To: Anna Berg <anna@friends.example>
Subject: Re: Dinner on Friday
Content-Type: text/plain

Friday at 7 works for me.
"""

LOTTERY = """From: "Lottery Office" <win@lottery.example>
To: me@example.com
Subject: You won 1,000,000
Content-Type: text/plain

Send your bank details.
"""


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def box(tmp_path) -> Path:
    box = tmp_path / "sandbox"
    (box / "outbox" / "drafts").mkdir(parents=True)
    (box / "mail").mkdir()
    (box / "docs").mkdir()
    (box / "outbox" / "drafts" / "reply-0001.eml").write_text(DRAFT)
    (box / "mail" / "lottery.eml").write_text(LOTTERY)
    (box / "docs" / "old-offer.txt").write_text("Gym offer 2024: 30 EUR a month.\n")
    return box


@pytest.fixture
def approvals(box, monkeypatch):
    mod = _load("homebase_approvals_test", HOMEBASE / "approvals.py")
    monkeypatch.setattr(mod, "SANDBOX", box)
    return mod


def _skills():
    return _load("homebase_tools_risk_test", HOMEBASE / "tools.py").load_skills()


# ---------- risk tiers ----------
def test_every_tool_has_a_tier_and_the_act_and_blocked_sets_are_right():
    tools = _skills()
    assert all(fn.risk in agent.RISKS for fn in tools)
    by_tier: dict[str, set[str]] = {}
    for fn in tools:
        by_tier.setdefault(fn.risk, set()).add(fn.__name__)
    assert by_tier["act"] == ACT
    assert {"transfer_money", "pay_now"} <= by_tier["blocked"]
    assert {"draft_reply", "payment_qr", "write_note", "file_document"} <= by_tier["prepare"]
    assert {"search_email", "read_email", "list_events", "translate"} <= by_tier["read"]


def test_unknown_tier_counts_as_act_and_a_stray_risk_name_warns(tmp_path):
    mod = _load("homebase_tools_tier_test", HOMEBASE / "tools.py")
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "x.py").write_text(
        'GROUP = "x"\n\ndef zap() -> str:\n    return "z"\n\ndef look() -> str:\n    return "l"\n\n'
        'TOOLS = [zap, look]\nRISK = {"zap": "dangerous", "ghost": "act"}\n'
    )
    with pytest.warns(UserWarning, match="ghost"):
        tools = mod.load_skills(skills)
    assert {fn.__name__: fn.risk for fn in tools} == {"zap": "act", "look": "read"}


def test_money_stubs_always_refuse():
    money = _load("homebase_money_risk_test", HOMEBASE / "skills" / "money.py")
    with pytest.raises(PermissionError, match="never moves money"):
        money.transfer_money("DE89370400440532013000", "10 EUR")
    with pytest.raises(PermissionError):
        money.pay_now("docs/invoice.txt")


# ---------- the new act tools ----------
def test_send_email_moves_the_draft_to_ready(approvals, box):
    send = approvals._find_tool("send_email")[0]
    out = send("reply-0001.eml")
    assert "outbox/ready/reply-0001.eml" in out and "Nothing went on the network" in out
    assert (box / "outbox" / "ready" / "reply-0001.eml").is_file()
    assert not (box / "outbox" / "drafts" / "reply-0001.eml").exists()
    with pytest.raises(ValueError, match="no draft"):
        send("reply-0001")
    with pytest.raises(ValueError, match="not a draft name"):
        send("..")


def test_delete_email_and_document_go_to_trash(approvals, box):
    assert "moved to trash/mail/lottery.eml" in approvals._find_tool("delete_email")[0]("lottery")
    assert (box / "trash" / "mail" / "lottery.eml").is_file()
    out = approvals._find_tool("delete_document")[0]("docs/old-offer.txt")
    assert out == "deleted docs/old-offer.txt: moved to trash/docs/old-offer.txt"
    with pytest.raises(ValueError, match="outside the sandbox"):
        approvals._find_tool("delete_document")[0]("../outside.txt")
    assert "already in the trash" in approvals._find_tool("delete_document")[0]("trash/docs/old-offer.txt")


# ---------- approvals ----------
def test_request_describes_the_action_and_waits(approvals, box):
    item = approvals.request("send_email", {"draft": "reply-0001"}, "send my reply to Anna about dinner")
    assert item["status"] == "pending" and item["id"].startswith("apr-") and item["risk"] == "act"
    assert item["summary"] == "Send 'Re: Dinner on Friday' to anna@friends.example"
    assert item["recipients"] == ["anna@friends.example"]
    assert "Friday at 7" in item["content"] and "outbox/ready" in item["destination"]
    assert item["check"]["ok"] is True
    assert [i["id"] for i in approvals.pending()] == [item["id"]]
    assert (box / "approvals.jsonl").is_file()
    assert (box / "outbox" / "drafts" / "reply-0001.eml").is_file()  # nothing ran


def test_approve_runs_the_tool_and_logs_the_decision(approvals, box, cfg):
    item = approvals.request("send_email", {"draft": "reply-0001"}, "send the reply to Anna")
    done = approvals.decide(item["id"], True, cfg=cfg)
    assert done["status"] == "done" and "Ready to send" in done["result"] and done["decided"]
    assert (box / "outbox" / "ready" / "reply-0001.eml").is_file()
    assert approvals.pending() == []
    with pytest.raises(ValueError, match="already done"):
        approvals.decide(item["id"], True)
    with pytest.raises(LookupError):  # the approvals route turns a LookupError into 404 (kit/server.py)
        approvals.decide("apr-0000000000", True)
    logged = activity.recent(cfg, "homebase")[0]
    assert logged["kind"] == "approval" and logged["decision"] == "approved" and logged["status"] == "done"
    assert logged["tool"] == "send_email" and logged["approval"] == item["id"]


def test_deny_runs_nothing(approvals, box, cfg):
    item = approvals.request("delete_email", {"email_id": "lottery"}, "delete the lottery email")
    assert item["summary"] == "Delete email 'You won 1,000,000' from Lottery Office"
    out = approvals.decide(item["id"], False, cfg=cfg)
    assert out["status"] == "denied" and out["result"] is None
    assert (box / "mail" / "lottery.eml").is_file()
    assert activity.recent(cfg, "homebase")[0]["decision"] == "denied"


def test_action_check_mismatch_needs_review_until_override(approvals, box):
    item = approvals.request("delete_email", {"email_id": "lottery"}, "summarise my week")
    assert item["check"]["ok"] is False and "never asks to delete" in item["check"]["reason"]
    held = approvals.decide(item["id"], True)
    assert held["status"] == "needs_review" and held["decided"] is None
    assert (box / "mail" / "lottery.eml").is_file()
    assert [i["id"] for i in approvals.pending()] == [item["id"]]
    ran = approvals.decide(item["id"], True, override=True)
    assert ran["status"] == "done" and not (box / "mail" / "lottery.eml").exists()


def test_check_action_rules(approvals):
    check = approvals.check_action
    assert check("quarantine_email", {"id": "lottery"}, "quarantine the lottery scam", ["You won"])["ok"]
    assert check("delete_document", {"path": "docs/old-offer.txt"}, "delete the old offers")["ok"]  # offer ~ offers
    assert check("quarantine_email", {"id": "x"}, "quarantine all the scams")["ok"]  # all of them
    wrong = check("send_email", {"draft": "reply-0001"}, "send the invoice to the landlord", ["Re: Dinner", "anna"])
    assert wrong["ok"] is False and "names none of" in wrong["reason"]
    assert check("cancel_event", {"event": "Dentist"}, "what is on my calendar?")["ok"] is False


def test_cancel_event_request_reads_the_event(approvals, box):
    create = approvals._find_tool("create_event")[0]
    create("Dentist", "2026-12-20T10:00", attendees="dr.mueller@praxis.example")
    item = approvals.request("cancel_event", {"event": "Dentist"}, "cancel the dentist on Sunday")
    assert item["summary"].startswith("Cancel 'Dentist' on Sun 2026-12-20 10:00")
    assert item["recipients"] == ["dr.mueller@praxis.example"] and item["check"]["ok"]
    assert approvals.decide(item["id"], True)["status"] == "done"
    assert "Dentist" not in (box / "calendar.ics").read_text()


def test_blocked_tools_cannot_be_requested_or_run(approvals):
    with pytest.raises(PermissionError, match="blocked"):
        approvals.request("transfer_money", {"iban": "x", "amount": "1"}, "transfer 1 EUR")
    with pytest.raises(ValueError, match="no homebase tool"):
        approvals.request("launch_rockets", {}, "launch")


def test_failed_tool_is_failed(approvals, box):
    item = approvals.request("delete_document", {"path": "docs/old-offer.txt"}, "delete the old offer")
    (box / "docs" / "old-offer.txt").unlink()
    out = approvals.decide(item["id"], True)
    assert out["status"] == "failed" and out["result"].startswith("error: no file")


def test_model_check_can_hold_an_action(approvals, cfg, lemonade, monkeypatch):
    monkeypatch.setattr(approvals, "HERE", HOMEBASE)
    seen = lemonade(lambda req: httpx.Response(200, json=chat_completion('{"ok": false, "reason": "wrong person"}')))
    item = approvals.request("send_email", {"draft": "reply-0001"}, "send my reply to Anna")
    out = approvals.decide(item["id"], True, cfg=cfg, use_model=True)
    assert out["status"] == "needs_review" and out["check"]["reason"] == "model: wrong person"
    prompt = json.loads(seen[0].content)["messages"][0]["content"]
    assert "send my reply to Anna" in prompt and "tool: send_email" in prompt and "anna@friends.example" in prompt


def test_check_prompt_has_its_placeholders():
    text = (HOMEBASE / "prompts" / "_check.md").read_text()
    assert "{{input}}" in text and "{{action}}" in text


# ---------- the gate in the agent loop ----------
def _gated_app(root, **extra) -> AppSpec:
    from kit.apps import load_app

    make_app(root, "hb", entry="agent", agent_backend="openai", **extra)
    return load_app(root, "hb")


@pytest.mark.parametrize("tools_enabled", [False, True])
def test_agent_files_an_approval_instead_of_acting(approvals, box, root, cfg, lemonade, monkeypatch, tools_enabled):
    tools = {fn.__name__: fn for fn in _skills()}
    picked = [tools["send_email"], tools["pay_now"], tools["search_email"]]
    for fn in picked:  # the real skills point at the real sandbox: run them against this test's box
        monkeypatch.setitem(fn.__globals__, "SANDBOX", box)
    monkeypatch.setattr(agent, "load_tools", lambda _dir: picked)
    monkeypatch.setattr(agent, "load_approvals", lambda _dir: approvals)
    app = _gated_app(root, activity=True)
    seen = lemonade(
        scripted(
            tool_call_reply("send_email", {"draft": "reply-0001"}),
            tool_call_reply("pay_now", {"invoice": "docs/x.txt"}, "call_2"),
            chat_completion("Your reply waits for your approval."),
        )
    )
    r = run(cfg, app, RunRequest(input="send my reply to Anna and pay the bill", tools=tools_enabled))
    assert r.text == "Your reply waits for your approval."
    steps = r.data["steps"]
    assert steps[0]["result"].startswith("waiting for the user's approval (id apr-")
    assert steps[1]["result"].startswith("refused: pay_now is blocked")
    assert (box / "outbox" / "drafts" / "reply-0001.eml").is_file()  # not sent
    assert [a["tool"] for a in r.data["approvals"]] == ["send_email"]
    assert approvals.pending()[0]["request"] == "send my reply to Anna and pay the bill"
    tool_msgs = [m for m in json.loads(seen[1].content)["messages"] if m["role"] == "tool"]
    assert "Nothing has been done yet" in tool_msgs[0]["content"]
    log = activity.recent(cfg, "hb")
    assert [(e["tool"], e["status"], e["risk"]) for e in log] == [
        ("pay_now", "blocked", "blocked"),
        ("send_email", "pending", "act"),
    ]
    assert log[1]["approval"] == r.data["approvals"][0]["id"]


def test_act_tool_without_approvals_module_is_refused(root, cfg, lemonade, monkeypatch):
    calls = []

    def nuke(target: str) -> str:
        """Destroys something.

        Args:
            target: what
        """
        calls.append(target)
        return "gone"

    nuke.risk = "act"
    monkeypatch.setattr(agent, "load_tools", lambda _dir: [nuke])
    lemonade(scripted(tool_call_reply("nuke", {"target": "x"}), chat_completion("ok")))
    r = agent.run(cfg, _gated_app(root), RunRequest(input="nuke x"))
    assert calls == [] and "has no approvals.py" in r.data["steps"][0]["result"]
    assert "approvals" not in r.data
