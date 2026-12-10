import base64
import datetime as dt
import json
import re
import shutil
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import ROOT, chat_completion, make_app
from kit.apps import RunRequest, load_app
from kit.capabilities import run as run_capability
from kit.capabilities import vault
from kit.server import create_app

TOPICS = ("washing|bosch", "insurance|policy", "beach|dog")
INVOICE = b"MediaMarkt invoice 2025-03-14\nBosch washing machine WGG244\nTotal EUR 649.00\nWarranty 2 years"
POLICY = b"Allianz household insurance policy 2024-11-02, yearly premium EUR 180"


def vector(text: str) -> list[float]:
    return [1.0 if re.search(t, text, re.I) else 0.0 for t in TOPICS] + [0.1]


class FakeLemonade:
    """Embeddings by topic; the classify step answers from `classify` (by uploaded file name), the photo step from
    `seen_text`, the answer step with `reply`. Records every chat request body."""

    def __init__(self, classify: dict | None = None, reply: str = "[D1] Invoice (2025-03-14)", seen_text="A dog"):
        self.classify = classify or {}
        self.reply, self.seen_text = reply, seen_text
        self.chats: list[dict] = []
        self.embedded: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if req.url.path.endswith("/embeddings"):
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            self.embedded += texts
            data = [{"object": "embedding", "index": i, "embedding": vector(t)} for i, t in enumerate(texts)]
            return httpx.Response(200, json={"object": "list", "data": data, "model": "e", "usage": {}})
        self.chats.append(body)
        content = body["messages"][0]["content"]
        if isinstance(content, list):  # the photo step
            return httpx.Response(200, json=chat_completion(self.seen_text))
        if content.startswith("You file documents"):
            name = re.search(r"Uploaded file name: (.+)", content).group(1).strip()
            reply = self.classify.get(name, "not json at all")
            return httpx.Response(200, json=chat_completion(reply if isinstance(reply, str) else json.dumps(reply)))
        return httpx.Response(200, json=chat_completion(self.reply))


def meta(title, date, folder, kind="invoice", tags=("bosch",), summary="Facts."):
    return {"title": title, "date": date, "folder": folder, "kind": kind, "tags": list(tags), "summary": summary}


@pytest.fixture
def app(cfg):
    shutil.copytree(ROOT / "apps" / "vault", cfg.root / "apps" / "vault", ignore=shutil.ignore_patterns("sandbox"))
    return load_app(cfg.root, "vault")


@pytest.fixture
def fake(lemonade, monkeypatch):
    monkeypatch.setattr(vault, "today", lambda: dt.date(2026, 2, 1))
    f = FakeLemonade(
        {
            "invoice.txt": meta("Invoice MediaMarkt Bosch washing machine", "2025-03-14", "Invoices/Household"),
            "policy.txt": meta("Allianz household insurance", "2024-11-02", "Insurance", kind="contract"),
        }
    )
    lemonade(f)
    return f


def test_internal_prompts_are_not_offered(app):
    assert app.prompts == ["system"]
    assert {"_classify", "_read"} <= {p.stem for p in (app.dir / "prompts").glob("*.md")}


def test_filing_names_dates_and_folders_a_document(cfg, app, fake):
    r = vault.ingest(cfg, app, "invoice.txt", INVOICE)
    assert r["path"] == "Invoices/Household/2025-03-14 Invoice MediaMarkt Bosch washing machine.txt"
    assert r["new_folder"] and not r["duplicate"] and r["tag"] == "D1"
    assert (vault.root(app) / r["path"]).read_bytes() == INVOICE
    assert r["url"].startswith("/api/apps/vault/files/Invoices/Household/")
    prompt = fake.chats[0]["messages"][0]["content"]
    assert "Today is 2026-02-01" in prompt and "(none yet)" in prompt and "Bosch washing machine" in prompt
    idx = vault.load(app)
    assert idx.vectors.shape[0] == len(idx.chunks) == 2  # the card + the text
    assert idx.chunks[0]["text"].startswith("Invoice MediaMarkt Bosch washing machine\nType: invoice")


def test_existing_folders_are_offered_and_reused(cfg, app, fake):
    vault.ingest(cfg, app, "invoice.txt", INVOICE)
    fake.classify["second.txt"] = meta("Invoice Bosch dryer", "2025-05-01", "invoices/household")
    r = vault.ingest(cfg, app, "second.txt", b"Bosch dryer invoice")
    assert r["folder"] == "Invoices/Household" and not r["new_folder"]
    assert "- Invoices/Household" in fake.chats[-1]["messages"][0]["content"]


def test_model_output_is_only_a_suggestion(cfg, app, fake):
    fake.classify["evil.txt"] = meta("a/b\\c: <title>", "14.03.2025", "../../etc/Cron/Deep/More", kind="X" * 50)
    r = vault.ingest(cfg, app, "evil.txt", b"text")
    assert r["folder"] == "etc/Cron" and r["date"] == "" and len(r["kind"]) == 30
    assert r["path"] == "etc/Cron/a b c title.txt"
    assert (vault.root(app) / r["path"]).is_file()
    assert vault.root(app).resolve() in (vault.root(app) / r["path"]).resolve().parents


def test_unparseable_reply_files_under_unsorted(cfg, app, fake):
    r = vault.ingest(cfg, app, "scan-0042.txt", b"something")
    assert r["path"] == "Unsorted/scan-0042.txt" and r["title"] == "scan-0042"


def test_same_bytes_are_filed_once_and_names_never_collide(cfg, app, fake):
    first = vault.ingest(cfg, app, "invoice.txt", INVOICE)
    again = vault.ingest(cfg, app, "copy.txt", INVOICE)
    assert again["duplicate"] and again["id"] == first["id"]
    fake.classify["other.txt"] = fake.classify["invoice.txt"]
    other = vault.ingest(cfg, app, "other.txt", INVOICE + b" page 2")
    assert other["path"].endswith("washing machine (2).txt")
    assert len(vault.load(app).docs) == 2


def test_photo_is_read_by_the_vision_model_from_the_preview(cfg, app, fake):
    fake.classify["IMG_1234.jpg"] = meta("Dog on the beach", "2025-07-01", "Photos", kind="photo")
    preview = "data:image/jpeg;base64," + base64.b64encode(b"small").decode()
    r = vault.ingest(cfg, app, "IMG_1234.jpg", b"\xff\xd8 big original", preview=preview)
    read = fake.chats[0]
    assert read["model"] == "mac-vision"
    assert read["messages"][0]["content"][1]["image_url"]["url"] == preview
    assert (vault.root(app) / r["path"]).read_bytes() == b"\xff\xd8 big original"  # the original is kept
    assert "A dog" in vault.text_of(app, r["id"])


def test_unsupported_and_scanned_files_are_refused(cfg, app, fake):
    from test_docs import make_pdf

    with pytest.raises(ValueError, match="files .pdf"):
        vault.ingest(cfg, app, "virus.exe", b"MZ")
    with pytest.raises(ValueError, match="photo of its pages"):
        vault.ingest(cfg, app, "scan.pdf", make_pdf([""]))
    assert not vault.load(app).docs


def test_asking_finds_the_document_and_quotes_the_passage(cfg, app, fake):
    vault.ingest(cfg, app, "policy.txt", POLICY)
    vault.ingest(cfg, app, "invoice.txt", INVOICE)
    fake.reply = '[D2] Invoice MediaMarkt Bosch washing machine (2025-03-14)\n"Total EUR 649.00"'
    req = RunRequest(input="Find the invoice for the washing machine I bought last year")
    r = run_capability(cfg, app, req)
    system = fake.chats[-1]["messages"][0]["content"]
    assert "Today is 2026-02-01" in system
    assert "[D1] 2024-11-02 | contract | Allianz household insurance | Insurance/" in system  # the catalog
    assert [d["tag"] for d in r.data["documents"]] == ["D2"]
    best = r.data["passages"][0]
    assert best["tag"] == "D2" and best["cited"] and best["url"].endswith(".txt")
    assert sum(p["tag"] == "D2" for p in r.data["passages"]) <= vault.PER_DOC


def test_the_card_finds_a_document_but_the_quote_is_its_own_text(cfg, app, fake):
    # Only the card mentions "insurance policy" for this one; its text doesn't. It must rank first, quoting its text.
    fake.classify["hr.txt"] = meta("Allianz insurance policy", "2024-11-02", "Insurance", kind="contract")
    vault.ingest(cfg, app, "hr.txt", b"Hausrat HR-4471-22, Kuendigung 3 Monate vor Ablauf")
    vault.ingest(cfg, app, "invoice.txt", INVOICE)
    hits = vault.search(cfg, app, "insurance policy")
    assert hits[0]["doc"].title == "Allianz insurance policy"
    assert hits[0]["text"].startswith("Hausrat HR-4471-22")
    assert not any(h["text"].startswith("Allianz insurance policy\nType:") for h in hits)


@pytest.mark.parametrize(
    ("date", "expected"),
    [
        ("2026-09-12", "2026-09-12 (89 days ago, 2 months)"),
        ("2025-03-14", "2025-03-14 (636 days ago, 1 year, 8 months)"),
        ("2026-12-09", "2026-12-09 (1 day ago)"),
        ("2026-12-10", "2026-12-10 (today)"),
        ("2027-01-01", "2027-01-01 (in 22 days)"),
        ("", "no date"),
    ],
)
def test_age_does_the_date_arithmetic_for_the_model(date, expected):
    assert vault.age(date, dt.date(2026, 12, 10)) == expected


def test_passages_carry_their_age(cfg, app, fake):
    vault.ingest(cfg, app, "invoice.txt", INVOICE)
    run_capability(cfg, app, RunRequest(input="washing machine warranty?"))
    assert "| 2025-03-14 (324 days ago, 10 months) |" in fake.chats[-1]["messages"][0]["content"]


def test_asking_an_empty_vault_says_what_to_do(cfg, app, fake):
    with pytest.raises(ValueError, match="vault is empty"):
        run_capability(cfg, app, RunRequest(input="anything"))


def test_delete_removes_file_index_rows_and_empty_folders(cfg, app, fake):
    a = vault.ingest(cfg, app, "invoice.txt", INVOICE)
    b = vault.ingest(cfg, app, "policy.txt", POLICY)
    vault.delete(app, a["id"])
    idx = vault.load(app)
    assert [d.id for d in idx.docs] == [b["id"]]
    assert not (vault.root(app) / "Invoices").exists()
    assert len(idx.vectors) == len(idx.chunks) and all(c["doc"] == b["id"] for c in idx.chunks)
    hits = vault.search(cfg, app, "washing machine")
    assert all(h["doc"].id == b["id"] for h in hits)


def test_switching_embedding_models_reindexes(cfg, app, fake):
    vault.ingest(cfg, app, "invoice.txt", INVOICE)
    cfg.models["embed"] = "other-embed"
    fake.embedded.clear()
    vault.search(cfg, app, "washing")
    assert len(fake.embedded) == 3  # both stored chunks again + the question
    assert vault.load(app).model == "other-embed"


def test_index_survives_a_restart(cfg, app, fake):
    vault.ingest(cfg, app, "invoice.txt", INVOICE)
    vault._cache.clear()
    idx = vault.load(app)
    assert idx.docs[0].title == "Invoice MediaMarkt Bosch washing machine"
    assert isinstance(idx.vectors, np.ndarray) and idx.vectors.shape == (2, len(TOPICS) + 1)


# ---------- the REST interface ----------
def test_rest_api_files_lists_searches_and_deletes(cfg, app, fake):
    api = TestClient(create_app(cfg))
    files = [("files", ("invoice.txt", INVOICE)), ("files", ("bad.exe", b"MZ"))]
    r = api.post("/api/apps/vault/vault", files=files).json()
    assert [f["tag"] for f in r["filed"]] == ["D1"] and "bad.exe" in r["errors"]
    listing = api.get("/api/apps/vault/vault").json()
    assert listing["folders"] == ["Invoices/Household"] and listing["documents"][0]["id"] == 1
    one = api.get("/api/apps/vault/vault/1").json()
    assert "Total EUR 649.00" in one["text"]
    hits = api.get("/api/apps/vault/vault/search", params={"q": "washing machine"}).json()["passages"]
    assert hits[0]["tag"] == "D1"
    assert api.get(listing["documents"][0]["url"]).content == INVOICE  # the file link works
    assert api.get("/api/apps/vault/files/.vault/index.json").status_code == 404  # the index is not served
    assert api.delete("/api/apps/vault/vault/1").json()["deleted"]["tag"] == "D1"
    assert api.get("/api/apps/vault/vault/1").status_code == 404


def test_rest_api_only_for_vault_apps(cfg, app):
    make_app(cfg.root, "notes")
    assert TestClient(create_app(cfg)).get("/api/apps/notes/vault").status_code == 404


def test_rest_api_needs_the_token_in_lan_mode(cfg, app):
    from kit.access import Access

    phone = TestClient(create_app(cfg, access=Access("t0k", hosts=["10.0.0.2"])), client=("10.0.0.9", 1))
    assert phone.get("/api/apps/vault/vault").status_code == 401
    assert phone.get("/api/apps/vault/vault", headers={"authorization": "Bearer t0k"}).status_code == 200


def test_vault_app_ships_its_prompts():
    app = load_app(ROOT, "vault")
    assert app.entry == "vault" and app.ui == "vault"
    for name in ("system", "_classify", "_read"):
        assert (Path(app.dir) / "prompts" / f"{name}.md").is_file()
