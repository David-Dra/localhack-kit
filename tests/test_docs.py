import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit.apps import RunRequest, load_app
from kit.capabilities import docs
from kit.capabilities import run as run_capability
from kit.config import load_config
from kit.server import create_app


def make_pdf(pages: list[str]) -> bytes:
    """A minimal valid PDF with one line of Helvetica text per page ('' = a page with no text, like a scan)."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_id = 3 + 2 * n
    for i, text in enumerate(pages):
        content_id = 4 + 2 * i
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_docx(paragraphs: list[str]) -> bytes:
    """The smallest .docx Word and mammoth accept: content types, the package rels and word/document.xml."""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName='
            '"/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.'
            'document.main+xml"/></Types>',
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
            '2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        doc = f'<?xml version="1.0"?><w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>'
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def make_pptx(slides: list[str]) -> bytes:
    from pptx import Presentation

    deck = Presentation()
    for text in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = text
    buf = io.BytesIO()
    deck.save(buf)
    return buf.getvalue()


def fake_lemonade(chat_text: str = "answer", ocr_text: str = "[no text]", rerank=None, downloaded=()):
    """Embeddings: [1, 0] if the text mentions apples, else [0, 1]. Chat: a fixed answer; the vision model (OCR)
    answers `ocr_text`. /reranking: rerank(query, documents) -> scores. GET /models lists `downloaded`."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path.endswith("/models"):
            listing = [{"id": m, "object": "model"} for m in downloaded]
            return httpx.Response(200, json={"object": "list", "data": listing})
        body = json.loads(req.content)
        if req.url.path.endswith("/embeddings"):
            inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
            data = [
                {"object": "embedding", "index": i, "embedding": [1.0, 0.0] if "apple" in t.lower() else [0.0, 1.0]}
                for i, t in enumerate(inputs)
            ]
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": data,
                    "model": body["model"],
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                },
            )
        if req.url.path.endswith("/reranking"):
            scores = rerank(body["query"], body["documents"])
            results = [{"index": i, "relevance_score": s} for i, s in enumerate(scores)]
            return httpx.Response(200, json={"results": sorted(results, key=lambda r: -r["relevance_score"])})
        if body.get("model") == "mac-vision":
            return httpx.Response(200, json=chat_completion(ocr_text))
        return httpx.Response(200, json=chat_completion(chat_text))

    return handler


@pytest.fixture(autouse=True)
def _fresh_reranker_cache():
    docs._reranker_cache.clear()
    yield
    docs._reranker_cache.clear()


@pytest.fixture
def app(cfg):
    make_app(
        cfg.root,
        "study-buddy",
        entry="docs",
        ui="docs",
        prompts={"system": "ANSWER from:\n{{context}}\nQ: {{input}}", "quiz": "QUIZ from:\n{{context}}"},
    )
    return load_app(cfg.root, "study-buddy")


def rows(cfg, session="s1"):
    con, _ = docs._connect(cfg)
    try:
        return con.execute("select file, page, text from chunks where session=? order by id", (session,)).fetchall()
    finally:
        con.close()


def test_txt_chunks_and_embeds(cfg, app, lemonade):
    seen = lemonade(fake_lemonade())
    text = ("word " * 400).strip()  # 1999 chars -> windows at 0, 700, 1400
    n = docs.add_document(cfg, app, "s1", "notes.txt", text.encode())
    assert n == 3
    assert [f for f, _, _ in rows(cfg)] == ["notes.txt"] * 3
    assert all(len(t) <= 800 for _, _, t in rows(cfg))
    embed_calls = [r for r in seen if r.url.path.endswith("/embeddings")]
    assert embed_calls and json.loads(embed_calls[0].content)["model"] == "mac-embed"


def test_pdf_pages_tagged(cfg, app, lemonade):
    lemonade(fake_lemonade())
    n = docs.add_document(cfg, app, "s1", "bio.pdf", make_pdf(["Cells are small.", "Apples grow on trees."]))
    assert n == 2
    assert [(f, p) for f, p, _ in rows(cfg)] == [("bio.pdf", 1), ("bio.pdf", 2)]


def test_documents_survive_a_restart_and_a_same_name_upload_replaces(cfg, app, lemonade):
    lemonade(fake_lemonade())
    docs.add_document(cfg, app, "s1", "fruit.txt", b"Apples are red.")
    docs.add_document(cfg, app, "s1", "cars.txt", b"Cars have wheels.")
    again = load_config(root=cfg.root)  # a new process reads the same runs/docs.sqlite
    assert docs.files(again, app, "s1") == {"fruit.txt": 1, "cars.txt": 1}
    docs.add_document(again, app, "s1", "fruit.txt", b"Apples are green.")
    assert [t for f, _, t in rows(cfg) if f == "fruit.txt"] == ["Apples are green."]
    assert docs.files(cfg, app, "other") == {}


def test_scanned_pdf_pages_are_read_by_the_vision_model(cfg, app, lemonade):
    seen = lemonade(fake_lemonade(ocr_text="Invoice 42: total 18.50 EUR"))
    n = docs.add_document(cfg, app, "s1", "scan.pdf", make_pdf(["", "Typed page with enough text on it."]))
    assert n == 2
    assert rows(cfg)[0] == ("scan.pdf", 1, "Invoice 42: total 18.50 EUR")
    vision = [json.loads(r.content) for r in seen if r.url.path.endswith("/chat/completions")]
    assert len(vision) == 1 and vision[0]["model"] == "mac-vision"  # only the page without a text layer
    parts = vision[0]["messages"][0]["content"]
    assert parts[0]["text"].startswith("This image is one page of a scanned document")
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_fast_ocr_reads_clear_scans_and_leaves_the_rest_to_the_vision_model(cfg, app, lemonade, monkeypatch):
    """Page 1 reads confidently on this machine; page 2 (say, handwriting) scores low and goes to the vision model."""
    seen = lemonade(fake_lemonade(ocr_text="Dear Anna, see you Tuesday"))
    reads = iter([0.97, 0.41])

    def read(picture):
        score = next(reads)
        return [docs.ocr.Line("Invoice 42: total 18.50 EUR", score, (0, 0, 10, 10))], 5

    monkeypatch.setattr(docs.ocr, "available", lambda: True)
    monkeypatch.setattr(docs.ocr, "read", read)
    docs.add_document(cfg, app, "s1", "scan.pdf", make_pdf(["", ""]))
    assert [t for _, _, t in rows(cfg)] == ["Invoice 42: total 18.50 EUR", "Dear Anna, see you Tuesday"]
    vision = [r for r in seen if r.url.path.endswith("/chat/completions")]
    assert len(vision) == 1  # only page 2


def test_too_many_scanned_pages_is_a_clear_error(cfg, app, lemonade, monkeypatch):
    lemonade(fake_lemonade(ocr_text="text"))
    monkeypatch.setattr(docs, "OCR_MAX_PAGES", 1)
    with pytest.raises(ValueError, match="2 pages have no text layer"):
        docs.add_document(cfg, app, "s1", "scan.pdf", make_pdf(["", ""]))


def test_empty_pdf_error(cfg, app, lemonade):
    lemonade(fake_lemonade())  # the vision model sees no text either
    with pytest.raises(ValueError, match="no text found in scan.pdf"):
        docs.add_document(cfg, app, "s1", "scan.pdf", make_pdf(["", ""]))


def test_word_and_powerpoint_files(cfg, app, lemonade):
    lemonade(fake_lemonade())
    assert docs.add_document(cfg, app, "s1", "essay.docx", make_docx(["Apples grow on trees.", "Pears too."])) == 1
    assert "Apples grow on trees." in rows(cfg)[0][2]
    assert docs.add_document(cfg, app, "s1", "deck.pptx", make_pptx(["Intro slide", "Apples slide"])) == 2
    assert [(f, p) for f, p, _ in rows(cfg) if f == "deck.pptx"] == [("deck.pptx", 1), ("deck.pptx", 2)]


def test_unsupported_type_error(cfg, app):
    with pytest.raises(ValueError, match=r"\.rtf"):
        docs.add_document(cfg, app, "s1", "essay.rtf", b"{\\rtf1}")


def test_cap_reached_message(cfg, app, lemonade, monkeypatch):
    lemonade(fake_lemonade())
    monkeypatch.setattr(docs, "MAX_CHUNKS", 4)
    docs.add_document(cfg, app, "s1", "a.txt", ("word " * 400).encode())  # 3 chunks
    with pytest.raises(ValueError, match="limit") as exc:
        docs.add_document(cfg, app, "s1", "b.txt", ("word " * 400).encode())  # 3 more > 4
    assert "4" in str(exc.value)
    assert len(rows(cfg)) == 3  # nothing partial added


@pytest.mark.parametrize("with_extension", [True, False])
def test_run_puts_top_chunks_in_prompt(cfg, app, lemonade, monkeypatch, with_extension):
    monkeypatch.setattr(docs, "USE_SQLITE_VEC", with_extension)  # sqlite-vec in SQLite, or numpy over the rows
    seen = lemonade(fake_lemonade("Apples are red [fruit.txt]"))
    for i in range(5):
        docs.add_document(cfg, app, "s1", f"cars{i}.txt", f"Cars number {i} have wheels.".encode())
    docs.add_document(cfg, app, "s1", "fruit.txt", b"Apples are red or green.")
    r = run_capability(cfg, app, RunRequest(input="What colour are apples?", session="s1"))
    assert r.text == "Apples are red [fruit.txt]"
    chat_body = json.loads([q for q in seen if q.url.path.endswith("/chat/completions")][0].content)
    system = chat_body["messages"][0]["content"]
    assert system.startswith("ANSWER from:\n[fruit.txt]")
    assert system.count("[cars") == 3  # top 4 = fruit + 3 cars
    assert r.data["sources"][0] == {"file": "fruit.txt", "page": None, "score": 1.0}
    assert r.data["ranked_by"] == "similarity"
    assert not [q for q in seen if q.url.path.endswith("/reranking")]  # no rerank model in this profile


def with_reranker(cfg):
    cfg.models["rerank"] = "test-reranker"
    return cfg


def test_reranker_reorders_the_candidates(cfg, app, lemonade, monkeypatch):
    with_reranker(cfg)
    # A runner can start the test during its first minute of uptime.
    monkeypatch.setattr(docs, "time", SimpleNamespace(monotonic=lambda: 10.0))
    # The reranker prefers the passage that names a number of wheels; embeddings can't tell the cars apart.
    seen = lemonade(
        fake_lemonade(rerank=lambda q, ds: [9.0 if "4 have" in d else -1.0 for d in ds], downloaded=["test-reranker"])
    )
    for i in range(6):
        docs.add_document(cfg, app, "s1", f"cars{i}.txt", f"Cars number {i} have wheels.".encode())
    hits = docs.top_chunks(cfg, app, "s1", "which cars have 4 wheels", k=2)
    assert hits[0][0].file == "cars4.txt" and hits[0][1] == 9.0
    call = json.loads([q for q in seen if q.url.path.endswith("/reranking")][0].content)
    assert call["model"] == "test-reranker" and len(call["documents"]) == 6  # k * CANDIDATES, capped by what exists
    r = run_capability(cfg, app, RunRequest(input="which cars have 4 wheels", session="s1"))
    assert r.data["ranked_by"] == "test-reranker" and r.data["sources"][0]["file"] == "cars4.txt"
    assert sum(q.url.path.endswith("/models") for q in seen) == 1


def test_the_reranker_is_found_in_the_first_minute_after_boot(cfg, lemonade, monkeypatch):
    """time.monotonic() counts from boot: on a fresh CI runner it is under 60, and the first lookup still asks."""
    with_reranker(cfg)
    lemonade(fake_lemonade(downloaded=["test-reranker"]))
    monkeypatch.setattr(docs.time, "monotonic", lambda: 5.0)
    assert docs.reranker(cfg) == "test-reranker"


def test_a_reranker_that_is_not_downloaded_is_never_called(cfg, app, lemonade):
    with_reranker(cfg)
    seen = lemonade(fake_lemonade(rerank=lambda q, ds: [0.0] * len(ds), downloaded=["mac-embed"]))
    docs.add_document(cfg, app, "s1", "fruit.txt", b"Apples are red.")
    assert docs.top_chunks(cfg, app, "s1", "apples")[0][0].file == "fruit.txt"
    assert not [q for q in seen if q.url.path.endswith("/reranking")]


def test_a_failing_reranker_falls_back_to_embedding_order(cfg, app, lemonade):
    with_reranker(cfg)

    def broken(q, ds):
        raise AssertionError  # becomes a 500 from the fake server

    handler = fake_lemonade(rerank=broken, downloaded=["test-reranker"])

    def wrapped(req):
        try:
            return handler(req)
        except AssertionError:
            return httpx.Response(500, json={"error": {"message": "rerank backend crashed"}})

    lemonade(wrapped)
    docs.add_document(cfg, app, "s1", "fruit.txt", b"Apples are red.")
    docs.add_document(cfg, app, "s1", "cars.txt", b"Cars have wheels.")
    assert [c.file for c, _ in docs.top_chunks(cfg, app, "s1", "apples", k=1)] == ["fruit.txt"]


def test_documents_from_another_embed_model_ask_for_a_re_upload(cfg, app, lemonade):
    lemonade(fake_lemonade())
    docs.add_document(cfg, app, "s1", "fruit.txt", b"Apples are red.")
    cfg.models["embed"] = "other-embed"
    with pytest.raises(ValueError, match="embedded with mac-embed"):
        docs.top_chunks(cfg, app, "s1", "apples")


def test_quiz_prompt_selectable(cfg, app, lemonade):
    seen = lemonade(fake_lemonade("1) ..."))
    docs.add_document(cfg, app, "default", "fruit.txt", b"Apples are red or green.")
    run_capability(cfg, app, RunRequest(input="", prompt="quiz"))
    chat_body = json.loads([q for q in seen if q.url.path.endswith("/chat/completions")][0].content)
    assert chat_body["messages"][0]["content"].startswith("QUIZ from:\n[fruit.txt]")


def test_run_without_documents_asks_for_upload(cfg, app):
    with pytest.raises(ValueError, match="document"):
        run_capability(cfg, app, RunRequest(input="hi", session="empty"))


def test_docs_endpoints(cfg, app, lemonade):
    lemonade(fake_lemonade())
    client = TestClient(create_app(cfg))
    r = client.post(
        "/api/apps/study-buddy/docs",
        data={"session": "s9"},
        files=[
            ("files", ("good.txt", b"Apples are tasty.", "text/plain")),
            ("files", ("scan.pdf", make_pdf([""]), "application/pdf")),
        ],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["added"] == {"good.txt": 1}
    assert "no text found in scan.pdf" in body["errors"]["scan.pdf"]
    listing = client.get("/api/apps/study-buddy/docs?session=s9").json()
    assert listing["files"] == {"good.txt": 1} and listing["chunks"] == 1
    assert ".docx" in listing["types"] and listing["ranked_by"] == "similarity"
    assert client.delete("/api/apps/study-buddy/docs?session=s9").json() == {"cleared": 1}
    assert client.get("/api/apps/study-buddy/docs?session=s9").json()["chunks"] == 0


def test_deleting_a_session_deletes_its_documents(cfg, app, lemonade):
    lemonade(fake_lemonade())
    client = TestClient(create_app(cfg))
    sid = client.post("/api/apps/study-buddy/sessions", json={}).json()["id"]
    docs.add_document(cfg, app, sid, "fruit.txt", b"Apples are red.")
    assert client.delete(f"/api/apps/study-buddy/sessions/{sid}").status_code == 200
    assert docs.files(cfg, app, sid) == {}
