"""apps/homebase/skills/intake.py: new items, classification (model and keyword fallback), feed cards."""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from tests.conftest import chat_completion

ROOT = Path(__file__).resolve().parent.parent
EML = """From: Stadtwerke <billing@stadtwerke.example>
Subject: Invoice 2026-118
Date: Thu, 10 Dec 2026 09:00:00 +0100
Content-Type: text/plain

Dear customer, please pay EUR 84.20 to IBAN DE00 1234. Payment due by 2026-12-24.
"""


@pytest.fixture
def intake(tmp_path, monkeypatch, cfg):
    spec = importlib.util.spec_from_file_location("homebase_intake", ROOT / "apps/homebase/skills/intake.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    box = tmp_path / "sandbox"
    (box / "inbox").mkdir(parents=True)
    (box / "mail").mkdir()
    monkeypatch.setattr(mod, "SANDBOX", box)
    monkeypatch.setattr(mod, "_cfg", lambda: cfg)
    return mod


def model_says(lemonade, data: dict):
    return lemonade(lambda request: httpx.Response(200, json=chat_completion(json.dumps(data))))


def test_module_shape(intake):
    assert intake.GROUP == "intake"
    assert [f.__name__ for f in intake.TOOLS] == ["new_items", "classify_item", "process_inbox", "feed", "run_action"]


def test_new_items_then_seen(intake, lemonade):
    lemonade(lambda request: httpx.Response(500))
    (intake.SANDBOX / "mail" / "0001.eml").write_text(EML)
    (intake.SANDBOX / "inbox" / "note.txt").write_text("Hi, see you Sunday! Love, Mum")
    items = intake.new_items()
    assert {i["path"] for i in items} == {"mail/0001.eml", "inbox/note.txt"}
    intake.process_inbox()
    assert intake.new_items() == []
    assert set(json.loads((intake.SANDBOX / ".seen.json").read_text())) == {"mail/0001.eml", "inbox/note.txt"}


def test_classify_with_model(intake, lemonade):
    (intake.SANDBOX / "mail" / "0001.eml").write_text(EML)
    answer = {
        "type": "invoice",
        "title": "Stadtwerke invoice",
        "date": "2026-12-10",
        "party": "Stadtwerke",
        "amount": "EUR 84.20",
        "deadline": "2026-12-24",
        "summary": "Electricity bill.",
        "suggested_actions": ["Pay it"],
    }
    seen = model_says(lemonade, answer)
    info = intake.classify_item("mail/0001.eml")
    assert info["type"] == "invoice" and info["amount"] == "EUR 84.20" and info["classified_by"] == "model"
    body = json.loads(seen[0].content)
    assert body["response_format"]["json_schema"]["schema"]["properties"]["type"]["enum"][0] == "invoice"
    assert "Invoice 2026-118" in body["messages"][0]["content"]


def test_classify_falls_back_to_keywords(intake, lemonade):
    lemonade(lambda request: httpx.Response(503))
    (intake.SANDBOX / "mail" / "0001.eml").write_text(EML)
    info = intake.classify_item("mail/0001.eml")
    assert info["classified_by"] == "keywords"
    assert info["type"] == "invoice"
    assert info["deadline"] == "2026-12-24"
    assert info["party"] == "Stadtwerke"
    assert "84.20" in info["amount"]


def test_classify_rejects_paths_outside_sandbox(intake):
    with pytest.raises(ValueError):
        intake.classify_item("../../etc/passwd")


def test_process_inbox_writes_cards_and_feed(intake, lemonade):
    model_says(
        lemonade,
        {
            "type": "scam",
            "title": "Your account is suspended",
            "date": "",
            "party": "Bank",
            "amount": "",
            "deadline": "",
            "summary": "Phishing.",
            "suggested_actions": [],
        },
    )
    (intake.SANDBOX / "inbox" / "a.txt").write_text("verify your account now")
    cards = intake.process_inbox()
    assert len(cards) == 1
    card = cards[0]
    assert {"id", "source", "type", "title", "summary", "actions"} <= card.keys()
    assert card["source"] == "inbox" and card["type"] == "scam"
    assert [a["tool"] for a in card["actions"]] == ["check_email", "quarantine_email"]
    assert card["actions"][0]["args"] == {"id": "a"}
    assert intake.feed(5) == cards
    assert intake.process_inbox() == []  # nothing new


def test_feed_newest_first_and_limit(intake):
    lines = [json.dumps({"id": str(i)}) for i in range(5)]
    (intake.SANDBOX / "feed.jsonl").write_text("\n".join(lines) + "\nnot json\n")
    assert [c["id"] for c in intake.feed(2)] == ["4", "3"]
    assert intake.feed() and len(intake.feed()) == 5


def test_every_type_maps_to_known_actions(intake):
    for kind, actions in intake.ACTIONS.items():
        assert kind in intake.TYPES and actions
