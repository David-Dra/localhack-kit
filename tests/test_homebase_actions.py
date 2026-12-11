"""apps/homebase/skills/intake.py: action cards carry args that fit the real tools, and run_action runs them."""

import importlib.util
import inspect
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kit import homebase, llm
from kit.capabilities import handpicked
from kit.capabilities.agent import load_tools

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


@pytest.fixture
def trust_policy(intake, monkeypatch, cfg):
    monkeypatch.setattr(handpicked, "available_models", lambda _: [{"id": cfg.models["chat"]}])
    return homebase.module(intake.APP_DIR.parent.parent, "handpicked_trust")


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


@pytest.mark.parametrize("kind", ["invoice", "scam"])
def test_invalid_iban_is_flagged_on_card_and_has_no_payment_action(intake, kind):
    name = "136-glaserei-invoice.eml"
    shutil.copy(SAMPLES / "mail" / name, intake.SANDBOX / "mail" / name)
    card = intake._card({"id": "bad-iban", "source": "mail", "path": f"mail/{name}"}, _info(kind))
    assert card["invalid_iban"] is True
    assert "payment_qr" not in {action["tool"] for action in card["actions"]}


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


def test_handpicked_unknown_card_queues_approval_once(intake, monkeypatch, cfg):
    root = intake.APP_DIR.parent.parent
    queue = homebase.module(root, "approvals")
    monkeypatch.setattr(queue, "SANDBOX", intake.SANDBOX)
    monkeypatch.setenv("HOMEBASE_HANDPICKED_TRUST", "1")
    monkeypatch.setattr(intake, "classify_item", lambda path: _info("invoice"))
    card = intake.process_inbox()[0]

    pending = intake.run_action(card["id"], 1)
    assert pending["status"] == "pending"
    assert not list((intake.SANDBOX / "outbox").glob("pay-*.png"))
    assert intake.run_action(card["id"], 1)["approval"] == pending["approval"]
    assert len(queue.pending()) == 1
    assert queue.decide(pending["approval"], False, cfg=None)["status"] == "denied"
    assert intake.run_action(card["id"], 1)["status"] == "denied"


def test_handpicked_trust_is_bound_to_model_classifier_and_card(intake, monkeypatch, cfg, trust_policy):
    root = intake.APP_DIR.parent.parent
    queue = homebase.module(root, "approvals")
    policy = trust_policy
    monkeypatch.setattr(queue, "SANDBOX", intake.SANDBOX)
    monkeypatch.setenv("HOMEBASE_HANDPICKED_TRUST", "1")
    model = cfg.models["chat"]
    signature = policy.classifier_signature(cfg)
    monkeypatch.setattr(
        llm,
        "chat_json",
        lambda *args, **kwargs: llm.Result(
            "", 10, model, data=_info("invoice"), schema="enforced", reported_model=model
        ),
    )
    card = next(card for card in intake.process_inbox() if card["path"] == f"mail/{INVOICE}.eml")
    report = {
        "model": model,
        "classifier_signature": signature,
        "buckets": {
            "invoice": {"correct": 9, "actual": 10, "predicted": 10},
            "scam": {"correct": 3, "actual": 3, "predicted": 3},
        },
    }
    report_file = intake.SANDBOX / "handpicked_trust.json"
    report_file.write_text(json.dumps(report))
    assert policy.status(cfg, intake.SANDBOX)["buckets"] == [
        {"type": "invoice", "correct": 9, "total": 10, "status": "trusted"},
        {"type": "scam", "correct": 3, "total": 3, "status": "review"},
    ]
    with homebase.request_config(cfg):
        assert intake.run_action(card["id"], 0)["status"] == "done"
        report["model"] = "Some-other-local-model"
        report_file.write_text(json.dumps(report))
        assert intake.run_action(card["id"], 1)["status"] == "pending"


def test_handpicked_evaluation_uses_homebase_schema(intake, monkeypatch, cfg, trust_policy):
    labels = intake.SANDBOX / "labels.json"
    labels.write_text(json.dumps({f"mail/{INVOICE}.eml": "invoice", f"mail/{NEWSLETTER}.eml": "newsletter"}))
    model = cfg.models["chat"]
    monkeypatch.setattr(
        llm,
        "chat_json",
        lambda *args, **kwargs: llm.Result(
            "", 10, model, data=_info("invoice"), schema="enforced", reported_model=model
        ),
    )
    assert trust_policy.evaluate(cfg, labels, intake.SANDBOX)["buckets"] == {
        "invoice": {"correct": 1, "actual": 1, "predicted": 2},
        "newsletter": {"correct": 0, "actual": 1, "predicted": 0},
    }


@pytest.mark.parametrize(
    "reported_model,backend", [(None, None), ("Some-other-local-model", None), ("active", "cloud")]
)
def test_handpicked_rejects_unconfirmed_local_reply(intake, monkeypatch, cfg, trust_policy, reported_model, backend):
    labels = intake.SANDBOX / "labels.json"
    path = f"mail/{INVOICE}.eml"
    labels.write_text(json.dumps({path: "invoice"}))
    monkeypatch.setenv("HOMEBASE_HANDPICKED_TRUST", "1")
    reported_model = cfg.models["chat"] if reported_model == "active" else reported_model
    monkeypatch.setattr(
        llm,
        "chat_json",
        lambda *args, **kwargs: llm.Result(
            "",
            10,
            cfg.models["chat"],
            data=_info("invoice"),
            schema="enforced",
            reported_model=reported_model,
            backend=backend,
        ),
    )
    assert "classification_model" not in intake.classify_item(path)
    with pytest.raises(ValueError, match="configured model did not classify"):
        trust_policy.evaluate(cfg, labels, intake.SANDBOX)


def test_handpicked_checks_catalog_before_transmitting_inbox_text(intake, monkeypatch, cfg):
    policy = homebase.module(intake.APP_DIR.parent.parent, "handpicked_trust")
    labels = intake.SANDBOX / "labels.json"
    path = f"mail/{INVOICE}.eml"
    labels.write_text(json.dumps({path: "invoice"}))
    monkeypatch.setenv("HOMEBASE_HANDPICKED_TRUST", "1")
    monkeypatch.setattr(handpicked, "available_models", lambda _: [])
    received = []
    monkeypatch.setattr(llm, "chat_json", lambda *args, **kwargs: received.append(args))
    assert intake.classify_item(path)["classified_by"] == "keywords"
    with pytest.raises(ValueError, match="downloaded direct local chat model"):
        policy.evaluate(cfg, labels, intake.SANDBOX)
    assert not received


def test_handpicked_gates_direct_preparation_and_batch_inbox_wrappers(intake, monkeypatch):
    monkeypatch.delenv("HOMEBASE_HANDPICKED_TRUST", raising=False)
    normal = {tool.__name__: tool.risk for tool in load_tools(intake.APP_DIR)}
    assert normal["tasks_from_inbox"] == "prepare"
    monkeypatch.setenv("HOMEBASE_HANDPICKED_TRUST", "1")
    guarded = {tool.__name__: tool.risk for tool in load_tools(intake.APP_DIR)}
    for tool in ("tasks_from_inbox", "contact_from_email", "save_attachments", "draft_reply", "payment_qr"):
        assert guarded[tool] == "act"
    assert guarded["process_inbox"] == guarded["run_action"] == "prepare"
    assert guarded["pay_now"] == "blocked"


def test_handpicked_signature_changes_with_effective_thinking(monkeypatch, cfg, trust_policy):
    monkeypatch.setenv("LOCALHACK_THINKING", "0")
    previous = trust_policy.classifier_signature(cfg)
    monkeypatch.setenv("LOCALHACK_THINKING", "1")
    assert previous != trust_policy.classifier_signature(cfg)


def test_handpicked_app_initialization_and_status_do_not_deadlock(tmp_path, monkeypatch):
    shutil.copytree(
        ROOT / "apps/homebase",
        tmp_path / "apps/homebase",
        ignore=shutil.ignore_patterns("sandbox", "samples", "__pycache__"),
    )
    monkeypatch.setenv("HOMEBASE_HANDPICKED_TRUST", "1")
    check = """
from pathlib import Path
import sys
from kit import homebase
from kit.config import Config

root = Path(sys.argv[1])
cfg = Config(root, "mac", "homebase", "http://127.0.0.1:13305/api/v1")
homebase._with_data(root)
assert homebase.module(root, "tools").TOOLS
assert homebase.trust_status(cfg) == {"enabled": True, "buckets": []}
"""
    subprocess.run([sys.executable, "-c", check, str(tmp_path)], cwd=ROOT, timeout=10, check=True)
