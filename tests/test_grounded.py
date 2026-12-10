import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_docs import make_pdf

from conftest import chat_completion, make_app
from kit.apps import RunRequest, load_app
from kit.capabilities import grounded
from kit.capabilities import run as run_capability
from kit.server import create_app

REFERENCE = """# Field guide

Read this first.

## Bleeding
Press hard on the wound for 10 minutes.

## Burns
Cool the burn under running water for 20 minutes.

### Chemical burns
Rinse for at least 20 minutes.
"""
TOPICS = ("bleed|wound", "burn", "cold|freez")


def vector(text: str) -> list[float]:
    import re

    v = [1.0 if re.search(t, text, re.I) else 0.0 for t in TOPICS] + [0.1]
    return v


class FakeLemonade:
    """Embeddings by topic keywords; chat answers with `reply` and records the messages it got."""

    def __init__(self, reply: str = "Press on it [S2].", cached: int | None = None):
        self.reply, self.cached = reply, cached
        self.chats: list[list[dict]] = []
        self.embedded: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if req.url.path.endswith("/embeddings"):
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            self.embedded += texts
            data = [{"object": "embedding", "index": i, "embedding": vector(t)} for i, t in enumerate(texts)]
            return httpx.Response(200, json={"object": "list", "data": data, "model": "e", "usage": {}})
        self.chats.append(body["messages"])
        out = chat_completion(self.reply)
        if self.cached is not None:
            out["usage"]["prompt_tokens_details"] = {"cached_tokens": self.cached}
        return httpx.Response(200, json=out)


@pytest.fixture(autouse=True)
def _fresh_index():
    grounded._index.clear()
    yield
    grounded._index.clear()


def make_guide(root: Path, **options) -> Path:
    app_dir = make_app(
        root,
        "guide",
        entry="grounded",
        prompts={"system": "Answer only from:\n{{context}}"},
        **options,
    )
    (app_dir / "knowledge").mkdir()
    (app_dir / "knowledge" / "guide.md").write_text(REFERENCE)
    return app_dir


def test_markdown_splits_at_headings_with_stable_ids(cfg):
    make_guide(cfg.root)
    secs = grounded.sections(load_app(cfg.root, "guide"))
    assert [(s.id, s.title) for s in secs] == [
        ("S1", "Field guide"),
        ("S2", "Bleeding"),
        ("S3", "Burns"),
        ("S4", "Chemical burns"),
    ]
    assert secs[1].block == "[S2] Bleeding (guide.md)\nPress hard on the wound for 10 minutes."


def test_txt_and_pdf_files_are_part_of_the_reference(cfg):
    app_dir = make_guide(cfg.root)
    (app_dir / "knowledge" / "extra.txt").write_text("Keep the person warm.")
    (app_dir / "knowledge" / "manual.pdf").write_bytes(make_pdf(["Check breathing first", ""]))
    titles = [s.title for s in grounded.sections(load_app(cfg.root, "guide"))]
    assert "extra part 1" in titles and "manual p.1" in titles


def test_auto_mode_picks_cag_when_it_fits(cfg):
    make_guide(cfg.root)
    app = load_app(cfg.root, "guide")
    assert grounded.mode(app, grounded.sections(app)) == "cag"
    make_guide(cfg.root / "small")  # same reference, tiny budget
    small = load_app(cfg.root / "small", "guide")
    small.options["cag_max_tokens"] = 10
    assert grounded.mode(small, grounded.sections(small)) == "rag"
    small.options["grounding"] = "magic"
    with pytest.raises(ValueError, match="auto, cag or rag"):
        grounded.mode(small, grounded.sections(small))


def test_cag_puts_the_whole_reference_in_an_identical_prefix(cfg, lemonade):
    make_guide(cfg.root)
    fake = FakeLemonade("Press hard [S2]. Not [S99].", cached=123)
    lemonade(fake)
    app = load_app(cfg.root, "guide")

    r1 = run_capability(cfg, app, RunRequest(input="It is bleeding a lot"))
    run_capability(cfg, app, RunRequest(input="What about a burn?"))

    first, second = fake.chats
    assert first[0]["content"] == second[0]["content"]  # byte-identical system prompt: the KV cache can be reused
    assert all(f"[S{i}]" in first[0]["content"] for i in range(1, 5))  # the whole reference
    assert first[1] == {"role": "user", "content": "It is bleeding a lot"}  # the question is never in the system
    assert fake.embedded == []  # no retrieval step
    assert r1.data["grounding"] == "cag"
    assert [s["id"] for s in r1.data["sources"]] == ["S2"]  # cited ids only, unknown ids dropped
    assert r1.data["reference"] == {
        "sections": 4,
        "tokens_estimate": r1.data["reference"]["tokens_estimate"],
        "used": 4,
    }
    assert r1.cached_tokens == 123


def test_rag_retrieves_matching_sections_and_embeds_once(cfg, lemonade):
    make_guide(cfg.root, grounding="rag", top_k=2)
    fake = FakeLemonade("Cool it [S3].")
    lemonade(fake)
    app = load_app(cfg.root, "guide")

    r = run_capability(cfg, app, RunRequest(input="I got a burn from the stove"))
    system = fake.chats[0][0]["content"]
    assert "[S3] Burns" in system and "[S4] Chemical burns" in system
    assert "[S2] Bleeding" not in system
    assert r.data["grounding"] == "rag"
    assert {s["id"]: s["cited"] for s in r.data["sources"]} == {"S3": True, "S4": False}
    assert all("score" in s for s in r.data["sources"])

    reference_embeds = len(fake.embedded) - 1  # minus the question
    run_capability(cfg, app, RunRequest(input="another burn question"))
    assert len(fake.embedded) == reference_embeds + 2  # second question: only the question is embedded

    (app.dir / "knowledge" / "guide.md").write_text(REFERENCE + "\n## Cold\nWarm them slowly.\n")
    run_capability(cfg, app, RunRequest(input="burn again"))
    assert len(fake.embedded) > reference_embeds + 3  # a changed reference is embedded again


def test_errors_are_readable(cfg):
    make_app(cfg.root, "empty", entry="grounded", prompts={"system": "{{context}}"})
    with pytest.raises(ValueError, match="no reference"):
        run_capability(cfg, load_app(cfg.root, "empty"), RunRequest(input="hi"))
    make_guide(cfg.root)
    with pytest.raises(ValueError, match="question"):
        run_capability(cfg, load_app(cfg.root, "guide"), RunRequest(input="  "))


def test_grounded_app_through_the_api(cfg, lemonade):
    make_guide(cfg.root)
    lemonade(FakeLemonade("Press on it [S2].", cached=50))
    r = TestClient(create_app(cfg)).post("/api/apps/guide/run", json={"input": "bleeding"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["data"]["sources"][0]["file"] == "S2 · Bleeding"
    assert body["cached_tokens"] == 50


def test_shipped_first_aid_reference_fits_cag():
    app = load_app(Path(__file__).resolve().parents[1], "first-aid")
    secs = grounded.sections(app)
    assert len(secs) >= 20 and grounded.mode(app, secs) == "cag"
    missing = [s.title for s in secs if "Get help" not in s.text and s.title != "First-aid basics"]
    assert not missing, f"every first-aid section says when to get help: {missing}"


def test_text_before_any_heading_is_titled_by_the_file(cfg):
    app_dir = make_guide(cfg.root)
    (app_dir / "knowledge" / "notes.md").write_text("Loose notes first.\n\n## Later\nMore.")
    titles = [s.title for s in grounded.sections(load_app(cfg.root, "guide"))]
    assert titles[-2:] == ["notes", "Later"]
