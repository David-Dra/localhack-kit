import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit.apps import RunRequest, load_app
from kit.capabilities import docs
from kit.capabilities import run as run_capability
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


def fake_lemonade(chat_text: str = "answer"):
    """Embeddings: [1, 0] if the text mentions apples, else [0, 1]. Chat: a fixed answer."""

    def handler(req: httpx.Request) -> httpx.Response:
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
        return httpx.Response(200, json=chat_completion(chat_text))

    return handler


@pytest.fixture(autouse=True)
def _empty_store():
    docs.STORE.clear()
    yield
    docs.STORE.clear()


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


def test_txt_chunks_and_embeds(cfg, app, lemonade):
    seen = lemonade(fake_lemonade())
    text = ("word " * 400).strip()  # 1999 chars -> windows at 0, 700, 1400
    n = docs.add_document(cfg, app, "s1", "notes.txt", text.encode())
    assert n == 3
    chunks = docs.STORE[("study-buddy", "s1")]
    assert [c.file for c in chunks] == ["notes.txt"] * 3
    assert all(len(c.text) <= 800 for c in chunks)
    embed_calls = [r for r in seen if r.url.path.endswith("/embeddings")]
    assert embed_calls and json.loads(embed_calls[0].content)["model"] == "mac-embed"


def test_pdf_pages_tagged(cfg, app, lemonade):
    lemonade(fake_lemonade())
    n = docs.add_document(cfg, app, "s1", "bio.pdf", make_pdf(["Cells are small.", "Apples grow on trees."]))
    assert n == 2
    assert [(c.file, c.page) for c in docs.STORE[("study-buddy", "s1")]] == [("bio.pdf", 1), ("bio.pdf", 2)]


def test_empty_pdf_error(cfg, app, lemonade):
    lemonade(fake_lemonade())
    with pytest.raises(ValueError, match="no text found in scan.pdf"):
        docs.add_document(cfg, app, "s1", "scan.pdf", make_pdf(["", ""]))


def test_unsupported_type_error(cfg, app):
    with pytest.raises(ValueError, match=r"\.docx"):
        docs.add_document(cfg, app, "s1", "essay.docx", b"PK..")


def test_cap_reached_message(cfg, app, lemonade, monkeypatch):
    lemonade(fake_lemonade())
    monkeypatch.setattr(docs, "MAX_CHUNKS", 4)
    docs.add_document(cfg, app, "s1", "a.txt", ("word " * 400).encode())  # 3 chunks
    with pytest.raises(ValueError, match="limit") as exc:
        docs.add_document(cfg, app, "s1", "b.txt", ("word " * 400).encode())  # 3 more > 4
    assert "4" in str(exc.value)
    assert len(docs.STORE[("study-buddy", "s1")]) == 3  # nothing partial added


def test_run_puts_top_chunks_in_prompt(cfg, app, lemonade):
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
    assert r.data["sources"][0]["file"] == "fruit.txt"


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
    assert client.delete("/api/apps/study-buddy/docs?session=s9").json() == {"cleared": 1}
    assert client.get("/api/apps/study-buddy/docs?session=s9").json()["chunks"] == 0
