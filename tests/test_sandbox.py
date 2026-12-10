import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import sandbox
from kit.apps import load_app
from kit.server import create_app

WRITER_TOOLS = '''
from pathlib import Path

SANDBOX = Path(__file__).resolve().parent / "sandbox"


def write_note(name: str, text: str) -> str:
    """Write a note into the sandbox.

    Args:
        name: file name
        text: what to write
    """
    path = SANDBOX / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return "ok"


TOOLS = [write_note]
'''


@pytest.fixture
def writer(cfg):
    app_dir = make_app(cfg.root, "writer", entry="agent", agent_backend="openai")
    (app_dir / "tools.py").write_text(WRITER_TOOLS)
    (app_dir / "sandbox").mkdir()
    return load_app(cfg.root, "writer")


def test_changed_lists_created_and_changed_files(writer):
    box = sandbox.folder(writer)
    (box / "keep.txt").write_text("same")
    (box / "edit.txt").write_text("old")
    (box / "move-me.txt").write_text("m")
    before = sandbox.snapshot(writer)

    (box / "edit.txt").write_text("new and longer")
    (box / "sub").mkdir()
    (box / "sub" / "new.md").write_text("# new")
    (box / ".hidden").write_text("x")
    os.rename(box / "move-me.txt", box / "sub" / "moved.txt")

    files = sandbox.changed(writer, before)
    assert [(f["path"], f["status"]) for f in files] == [
        ("edit.txt", "changed"),
        ("sub/moved.txt", "created"),  # a move shows up at its new path
        ("sub/new.md", "created"),
    ]
    assert files[2]["size"] == 5
    assert files[2]["url"] == "/api/apps/writer/files/sub/new.md"


def test_no_sandbox_folder_means_no_files(cfg):
    make_app(cfg.root, "plain")
    app = load_app(cfg.root, "plain")
    assert sandbox.snapshot(app) == {}
    assert sandbox.changed(app, {}) == []


def test_resolve_stays_inside_the_sandbox(writer, tmp_path):
    box = sandbox.folder(writer)
    (box / "ok.txt").write_text("fine")
    (box / "dir").mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    os.symlink(outside, box / "link.txt")

    assert sandbox.resolve(writer, "ok.txt") == (box / "ok.txt").resolve()
    for bad in ("../app.yaml", "link.txt", "dir", "missing.txt", "", str(outside)):
        with pytest.raises(FileNotFoundError):
            sandbox.resolve(writer, bad)


def test_agent_run_links_the_file_it_wrote(cfg, writer, lemonade):
    replies = [
        {
            **chat_completion(""),
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {
                                    "name": "write_note",
                                    "arguments": json.dumps({"name": "my notes/a b.md", "text": "# hello"}),
                                },
                            }
                        ],
                    },
                }
            ],
        },
        chat_completion("Saved it.", tokens=5),
    ]
    lemonade(lambda req: httpx.Response(200, json=replies.pop(0)))
    api = TestClient(create_app(cfg))

    r = api.post("/api/apps/writer/run", json={"input": "save a note"}).json()
    assert r["text"] == "Saved it."
    assert r["output_tokens"] == 8  # 4 completion tokens per call, two calls
    [f] = r["data"]["files"]
    assert f["path"] == "my notes/a b.md" and f["status"] == "created"
    assert f["url"] == "/api/apps/writer/files/my%20notes/a%20b.md"

    got = api.get(f["url"])
    assert got.status_code == 200
    assert got.text == "# hello"
    assert got.headers["content-security-policy"] == "sandbox"
    assert got.headers["x-content-type-options"] == "nosniff"


def test_files_a_tools_module_creates_on_import_are_not_reported(cfg, writer, lemonade):
    tools = writer.dir / "tools.py"
    tools.write_text(tools.read_text() + '\n(SANDBOX / "seeded.txt").write_text("sample")\n')
    lemonade(lambda req: httpx.Response(200, json=chat_completion("Nothing to do.")))
    r = TestClient(create_app(cfg)).post("/api/apps/writer/run", json={"input": "hi"}).json()
    assert (sandbox.folder(writer) / "seeded.txt").is_file()
    assert r["data"]["files"] == []


def test_file_route_refuses_paths_outside_the_sandbox(cfg, writer):
    api = TestClient(create_app(cfg))
    for path in ("app.yaml", "..%2Fapp.yaml", "%2E%2E/app.yaml", "nope.txt"):
        assert api.get(f"/api/apps/writer/files/{path}").status_code == 404, path
    assert api.get("/api/apps/nobody/files/x.txt").status_code == 404
