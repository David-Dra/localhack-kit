"""Rename decisions (kit/rename.apply / undo): only approved files change, never overwritten, undo puts a batch back."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kit import llm, rename
from kit.config import ROOT


@pytest.fixture
def folder(root: Path, cfg, monkeypatch) -> Path:
    """Three scanned files with pending proposals: a.txt, b.txt, c.txt -> 2026-03-1N_finance_rechnung_telekom.txt."""
    shutil.copytree(ROOT / "apps" / "_rename", root / "apps" / "_rename")
    docs = root / "scan-me"
    docs.mkdir()
    (root / "runs" / "rename").mkdir(parents=True)
    (root / "runs" / "rename" / "roots.yaml").write_text(yaml.safe_dump({"docs": str(docs)}))
    for n, name in enumerate(("a", "b", "c"), start=1):
        (docs / f"{name}.txt").write_text(f"Telekom Rechnung Nummer {n}")

    def fake(cfg, messages, schema, **kw):
        n = messages[-1]["content"].split("Rechnung Nummer ")[1][0]
        data = {
            "date": f"2026-03-1{n}",
            "area": "finance",
            "type": "Rechnung",
            "party": "Telekom",
            "extra": "",
            "confidence": 0.95,
            "reason": "test",
        }
        return llm.Result("", 5, "mac-chat", data=data, schema="enforced")

    monkeypatch.setattr(llm, "chat_json", fake)
    rename.scan(cfg, "docs")
    return docs


def ids(cfg) -> dict[str, str]:
    return {p["old"]: p["id"] for p in rename.proposals(cfg.root)}


def names(docs: Path) -> list[str]:
    return sorted(p.name for p in docs.iterdir())


def test_only_approved_files_are_renamed(cfg, folder):
    i = ids(cfg)
    out = rename.apply(cfg, [{"id": i["a.txt"], "choice": "approve"}, {"id": i["b.txt"], "choice": "reject"}])
    assert out["renamed"] == 1 and out["skipped"] == []
    assert names(folder) == ["2026-03-11_finance_rechnung_telekom.txt", "b.txt", "c.txt"]
    status = {p["old"]: p["status"] for p in rename.proposals(cfg.root, status=None)}
    assert status == {"a.txt": "renamed", "b.txt": "rejected", "c.txt": "pending"}


def test_edited_name_is_used_and_normalised(cfg, folder):
    i = ids(cfg)
    rename.apply(cfg, [{"id": i["a.txt"], "choice": "edit", "name": "2026-03-11_Finance_Rechnung Telekom März"}])
    assert "2026-03-11_finance_rechnung-telekom-maerz.txt" in names(folder)


def test_edit_without_a_name_changes_nothing(cfg, folder):
    out = rename.apply(cfg, [{"id": ids(cfg)["a.txt"], "choice": "edit"}])
    assert out["renamed"] == 0 and names(folder) == ["a.txt", "b.txt", "c.txt"]


def test_changed_file_is_skipped(cfg, folder):
    (folder / "a.txt").write_text("someone edited this file after the scan")
    out = rename.apply(cfg, [{"id": ids(cfg)["a.txt"], "choice": "approve"}])
    assert out["renamed"] == 0 and "changed" in out["skipped"][0]["why"]
    assert "a.txt" in names(folder)


def test_existing_target_gets_a_suffix_not_overwritten(cfg, folder):
    (folder / "2026-03-11_finance_rechnung_telekom.txt").write_text("already here")
    rename.apply(cfg, [{"id": ids(cfg)["a.txt"], "choice": "approve"}])
    assert (folder / "2026-03-11_finance_rechnung_telekom.txt").read_text() == "already here"
    assert (folder / "2026-03-11_finance_rechnung_telekom-2.txt").read_text() == "Telekom Rechnung Nummer 1"


def test_undo_restores_the_whole_batch(cfg, folder):
    i = ids(cfg)
    out = rename.apply(cfg, [{"id": i[n], "choice": "approve"} for n in ("a.txt", "b.txt", "c.txt")])
    assert out["renamed"] == 3
    back = rename.undo(cfg, out["batch_id"])
    assert back["restored"] == 3 and names(folder) == ["a.txt", "b.txt", "c.txt"]
    assert {p["status"] for p in rename.proposals(cfg.root, status=None)} == {"pending"}


def test_a_second_apply_of_the_same_item_does_nothing(cfg, folder):
    item = {"id": ids(cfg)["a.txt"], "choice": "approve"}
    rename.apply(cfg, [item])
    again = rename.apply(cfg, [item])
    assert again["renamed"] == 0 and again["skipped"][0]["why"] == "already decided"
    assert names(folder) == ["2026-03-11_finance_rechnung_telekom.txt", "b.txt", "c.txt"]


def test_routes_refuse_other_computers(cfg, folder):
    app = FastAPI()
    app.include_router(rename.router(cfg))
    client = TestClient(app)  # its client address is "testclient", not localhost
    for method, path, body in (
        ("get", "/api/rename/proposals", None),
        ("post", "/api/rename/decisions", {"items": [{"id": ids(cfg)["a.txt"], "choice": "approve"}]}),
        ("post", "/api/rename/scan", {"root": "docs"}),
        ("post", "/api/rename/undo", {"batch_id": "b-x"}),
    ):
        assert getattr(client, method)(path, **({"json": body} if body else {})).status_code == 403
    assert names(folder) == ["a.txt", "b.txt", "c.txt"]
