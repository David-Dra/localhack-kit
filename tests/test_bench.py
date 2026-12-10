import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion
from kit import bench

SUITE = bench.load_suite()


def task(kind: str, **grade) -> dict:
    return {"id": "t", "category": "x", "input": "q", "grade": {"kind": kind, **grade}}


def call(name: str, **args) -> list[dict]:
    return [{"name": name, "arguments": json.dumps(args)}]


# ---------- the shipped suite ----------
def test_shipped_suite_is_valid_and_covers_every_category():
    assert len(SUITE["tasks"]) >= 12
    cats = {t["category"] for t in SUITE["tasks"]}
    assert cats == set(SUITE["categories"])
    tool_tasks = [t for t in SUITE["tasks"] if t["grade"]["kind"] == "tool"]
    from kit import toolbox

    assert all(t["grade"]["name"] in toolbox.CATALOG and t.get("tools") for t in tool_tasks)


def test_suite_typos_fail_loudly(tmp_path):
    bad = tmp_path / "suite.yaml"
    bad.write_text("categories: {a: A}\ntasks:\n  - {id: x, category: b, input: q, grade: {kind: number, value: 1}}\n")
    with pytest.raises(ValueError, match="unknown category"):
        bench.load_suite(bad)
    bad.write_text("categories: {a: A}\ntasks:\n  - {id: x, category: a, input: q, grade: {kind: vibes}}\n")
    with pytest.raises(ValueError, match="grade kind"):
        bench.load_suite(bad)
    bad.write_text(
        "categories: {a: A}\ntasks:\n  - {id: x, category: a, input: q, grade: {kind: word, answer: y}}\n"
        "  - {id: x, category: a, input: q, grade: {kind: word, answer: y}}\n"
    )
    with pytest.raises(ValueError, match="unique id"):
        bench.load_suite(bad)


# ---------- grading ----------
def test_grade_tool_calls():
    t = task("tool", name="calculate", args={"expression": {"calc": 423.2}})
    assert bench.grade(t, "", call("calculate", expression="0.23 * 1840"))[0] == 1.0
    assert bench.grade(t, "", call("calculate", expression="23% of 1840"))[0] == 1.0
    assert bench.grade(t, "", call("calculate", expression="0.32 * 1840"))[0] == 0.25
    assert bench.grade(t, "", call("convert_units", value=1))[0] == 0.0
    assert bench.grade(t, "It is 423.2", [])[0] == 0.0
    # written as text: the kit's loop would still run it, so part marks
    score, why = bench.grade(t, 'calculate({"expression": "0.23*1840"})', [], {"calculate"})
    assert score == 0.75 and "as text" in why
    u = task("tool", name="convert_units", args={"value": {"number": 26.2}, "from_unit": {"one_of": ["mi", "miles"]}})
    assert bench.grade(u, "", call("convert_units", value="26.2", from_unit="Miles", to_unit="km"))[0] == 1.0
    assert bench.grade(u, "", call("convert_units", value=26, from_unit="mi"))[0] == 0.25


def test_grade_no_tool():
    t = task("no_tool", any=["buenos días", "buenos dias"])
    assert bench.grade(t, "¡Buenos días!", [])[0] == 1.0
    assert bench.grade(t, "Hola", [])[0] == 0.5
    assert bench.grade(t, "", call("current_time"))[0] == 0.0


@pytest.mark.parametrize(
    ("reply", "score"),
    [
        ("155", 1.0),
        ("155 minutes", 1.0),
        ("17:10 - 14:35 = 155", 0.75),
        ("155, not 160", 0.0),
        ("17 - 9 = 8 sheep", 0.0),
        ("about 2.5 hours", 0.0),
    ],
)
def test_grade_number(reply, score):
    assert bench.grade(task("number", value=155), reply, [])[0] == score


def test_grade_word_json_lines_lipogram_and_length():
    assert bench.grade(task("word", answer="Cleo"), "Cleo.", [])[0] == 1.0
    assert bench.grade(task("word", answer="Cleo"), "The youngest is Cleo.", [])[0] == 0.5
    assert bench.grade(task("word", answer="yes"), "<think>hmm</think>YES", [])[0] == 1.0
    assert bench.grade(task("lines", count=2), "A\nB</think>A\nB", [])[0] == 1.0  # reasoning without <think>
    j = task("json", fields={"name": "Maria Lopez", "age": 34, "refund": True})
    assert bench.grade(j, '{"name": "maria lopez", "age": 34, "refund": true}', [])[0] == 1.0
    assert bench.grade(j, 'Sure!\n```json\n{"name": "Maria Lopez", "age": 34, "refund": true}\n```', [])[0] == 0.75
    assert bench.grade(j, '{"name": "Maria", "age": "34", "refund": true}', [])[0] == pytest.approx(1 / 3, abs=0.01)
    assert bench.grade(j, "no json here", [])[0] == 0.0
    lst = task("json", list=["mercury", "venus", "earth"])
    assert bench.grade(lst, '["Venus", "Mercury", "Earth"]', [])[0] == 1.0
    assert bench.grade(lst, '["mercury", "venus", "mars"]', [])[0] == 0.0
    lines = task("lines", count=3)
    assert bench.grade(lines, "Apple\nBanana\nCherry\n", [])[0] == 1.0
    assert bench.grade(lines, "1. Apple\n2. Banana\n3. Cherry", [])[0] == 0.5
    assert bench.grade(lines, "Apple, banana, cherry", [])[0] == 0.0
    lip = task("lipogram", letter="e", min_words=6)
    assert bench.grade(lip, "A calm big bay, warm and vast, at dawn.", [])[0] == 1.0
    assert bench.grade(lip, "The sea is calm.", [])[0] == 0.0
    assert bench.grade(lip, "A calm bay.", [])[0] == 0.0
    short = task("max_words", max=5, any=["local"])
    assert bench.grade(short, "Runs AI local.", [])[0] == 1.0
    assert bench.grade(short, "Runs AI on this computer.", [])[0] == 0.5


# ---------- running and the leaderboard ----------
def models_body(*ids):
    return {
        "object": "list",
        "data": [
            {"id": i, "object": "model", "created": 0, "owned_by": "x", "labels": ["chat", "tool-calling"], "size": s}
            for i, s in ids
        ]
        + [{"id": "emb", "object": "model", "created": 0, "owned_by": "x", "labels": ["embeddings"], "size": 0.1}],
    }


@pytest.fixture
def fake(lemonade):
    """Lemonade with two chat models. Model "good-GGUF" calls the right tools and answers right; "bad-GGUF" says hi."""
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json=models_body(("good-GGUF", 2.3), ("bad-GGUF", 0.7)))
        body = json.loads(req.content)
        seen.append(body)
        if body["model"] == "bad-GGUF" or body.get("max_tokens") == 1:
            return httpx.Response(200, json=chat_completion("hi", model=body["model"]))
        if body.get("tools"):
            reply = chat_completion("", model="good-GGUF")
            reply["choices"][0]["message"] = {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "c1", "type": "function",
                                "function": {"name": "calculate", "arguments": '{"expression": "0.23 * 1840"}'}}],
            }  # fmt: skip
            return httpx.Response(200, json=reply)
        return httpx.Response(200, json=chat_completion("155", model="good-GGUF"))

    lemonade(handler)
    return seen


def test_models_lists_chat_models_with_size_and_defaults(cfg, fake):
    (cfg.root / "profiles" / "mac.yaml").write_text(
        (cfg.root / "profiles" / "mac.yaml").read_text() + "bench: [bad-GGUF]\n"
    )
    ms = bench.models(cfg)
    assert [m["id"] for m in ms] == ["bad-GGUF", "good-GGUF"]  # smallest first, no embedding model
    assert ms[0]["default"] and not ms[1]["default"] and ms[1]["size_gb"] == 2.3


def test_run_task_grades_saves_and_ranks(cfg, fake):
    run = bench.warm(cfg, "good-GGUF")["run"]
    assert bench.RUN_ID.match(run)
    r = bench.run_task(cfg, "good-GGUF", "tool-percent", run)
    assert r["score"] == 1.0 and r["calls"][0]["name"] == "calculate"
    sent = fake[-1]
    assert sent["temperature"] == 0 and sent["messages"][0]["role"] == "system"
    assert "calculate" in {t["function"]["name"] for t in sent["tools"]}
    assert "look_at_image" not in {t["function"]["name"] for t in sent["tools"]}
    assert bench.run_task(cfg, "good-GGUF", "math-minutes", run)["score"] == 1.0
    bench.warm(cfg, "bad-GGUF", run)
    bench.run_task(cfg, "bad-GGUF", "tool-percent", run)
    bench.run_task(cfg, "bad-GGUF", "math-minutes", run)
    board = bench.leaderboard(cfg)
    assert [row["model"] for row in board["rows"]] == ["good-GGUF", "bad-GGUF"]
    good = board["rows"][0]
    assert good["overall"] == 1.0 and good["categories"]["tools"] == 1.0 and good["categories"]["json"] is None
    assert good["tasks"] == 2 and board["total_tasks"] == len(SUITE["tasks"])
    assert board["rows"][1]["overall"] == 0.0
    lines = (cfg.root / "runs" / "bench" / f"{run}.jsonl").read_text().splitlines()
    assert [json.loads(line)["kind"] for line in lines] == ["load", "task", "task", "load", "task", "task"]


def test_latest_result_wins_across_runs(cfg, fake):
    bench.run_task(cfg, "bad-GGUF", "math-minutes", "20260101-000000")
    bench.run_task(cfg, "good-GGUF", "math-minutes", "20260101-000000")
    rows = {r["model"]: r for r in bench.leaderboard(cfg)["rows"]}
    assert rows["bad-GGUF"]["overall"] == 0.0
    assert bench.clear(cfg) == 1 and bench.leaderboard(cfg)["rows"] == []


def test_leaderboard_grades_saved_replies_again(cfg):
    folder = cfg.root / "runs" / "bench"
    folder.mkdir(parents=True)
    old = {
        "kind": "task",
        "run": "20260101-000000",
        "model": "m",
        "task": "logic-sheep",
        "category": "old",
        "score": 0.5,
        "why": "graded by an older rule",
        "reply": "17 - 9 = 8 sheep",
        "calls": [],
        "at": "2026-01-01",
    }
    broken = {**old, "task": "math-price", "reply": "", "error": "template has no tools", "why": "error: x", "score": 0}
    (folder / "20260101-000000.jsonl").write_text(json.dumps(old) + "\n" + json.dumps(broken) + "\n")
    row = bench.leaderboard(cfg)["rows"][0]
    sheep = next(r for r in row["results"] if r["task"] == "logic-sheep")
    assert sheep["score"] == 0.0 and sheep["category"] == "reasoning"
    assert next(r for r in row["results"] if r["task"] == "math-price")["why"] == "error: x"


def test_refusals(cfg, fake):
    with pytest.raises(ValueError, match="not a downloaded chat model"):
        bench.warm(cfg, "emb")
    with pytest.raises(ValueError, match="unknown task"):
        bench.run_task(cfg, "good-GGUF", "nope", "20260101-000000")
    with pytest.raises(ValueError, match="bad run id"):
        bench.run_task(cfg, "good-GGUF", "math-minutes", "../../etc")


def test_api(cfg, fake):
    from kit.server import create_app

    client = TestClient(create_app(cfg))
    page = client.get("/api/bench").json()
    assert len(page["tasks"]) == len(SUITE["tasks"]) and page["rows"] == []
    run = client.post("/api/bench/warm", json={"model": "good-GGUF"}).json()["run"]
    r = client.post("/api/bench/task", json={"model": "good-GGUF", "task": "math-minutes", "run": run})
    assert r.status_code == 200 and r.json()["score"] == 1.0
    assert client.get("/api/bench/results").json()["rows"][0]["model"] == "good-GGUF"
    assert client.post("/api/bench/task", json={"model": "x", "task": "math-minutes", "run": run}).status_code == 400
    assert client.delete("/api/bench/results").json() == {"deleted_runs": 1}
