"""Wind's agent pool (kit/pool.py): background agents, the run limit, tiles, colours and decisions.

Lemonade is faked by a small "brain": a task that says `CALL <tool> {json}` makes the model call that tool once, and
any turn after a tool result or after David confirmed something ends with the answer "finished".
"""

import asyncio
import json
import re
import shutil
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent import hide_gaia, tool_call_reply

from conftest import chat_completion
from kit.pool import PALETTE, Pool, tile_for

REPO = Path(__file__).resolve().parents[1]
CALL = re.compile(r"CALL (\w+) (\{.*?\})")
BUMP = '''

def bump(note: str) -> str:
    """Count one action (tests only).

    Args:
        note: what to count
    """
    with (HERE / "sandbox" / "bumps.txt").open("a", encoding="utf-8") as f:
        f.write(note + "\\n")
    return "bumped"


bump.risk = "act"
TOOLS.append(bump)
'''


def brain(gate: threading.Event | None = None):
    def handler(req: httpx.Request) -> httpx.Response:
        if gate is not None:
            assert gate.wait(10), "test gate never opened"
        messages = json.loads(req.content)["messages"]
        said = " ".join(str(m.get("content") or "") for m in messages if m["role"] != "tool")
        m = CALL.search(said)
        if messages[-1]["role"] == "tool" or "David confirmed" in said or not m:
            return httpx.Response(200, json=chat_completion("finished"))
        return httpx.Response(200, json=tool_call_reply(m.group(1), json.loads(m.group(2))))

    return handler


@pytest.fixture
def make(root, cfg, lemonade, monkeypatch):
    """make(max_running, tiles, gate) -> (pool, requests seen, the app's sandbox)."""
    for app in ("wind", "web-agent", "desk-agent"):
        shutil.copytree(REPO / "apps" / app, root / "apps" / app, ignore=shutil.ignore_patterns("sandbox"))
    tools = root / "apps" / "wind" / "tools.py"
    tools.write_text(tools.read_text(encoding="utf-8") + BUMP, encoding="utf-8")
    hide_gaia(monkeypatch)
    gates: list[threading.Event] = []

    def build(max_running: int = 4, tiles: dict | None = None, gate: threading.Event | None = None):
        if gate is not None:
            gates.append(gate)
        seen = lemonade(brain(gate))
        return Pool(cfg, max_running, tiles or {0: 4, 1: 2}), seen, root / "apps" / "wind" / "sandbox"

    yield build
    for gate in gates:  # let blocked turns end before the fake Lemonade goes away
        gate.set()


def wait_for(pool: Pool, agent_id: str, *states: str, timeout: float = 10) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        a = pool.get(agent_id)
        if a["state"] in states:
            return a
        time.sleep(0.01)
    raise AssertionError(f"{agent_id} stayed {pool.get(agent_id)['state']}, expected {states}")


def task(tool: str = "bump", **args) -> str:
    return f"CALL {tool} {json.dumps(args or {'note': 'one'})}"


def prompts(seen: list) -> list[str]:
    return [json.dumps(json.loads(r.content)["messages"]) for r in seen]


def test_tile_for_gives_the_lowest_free_tile_on_that_screen():
    assert tile_for(0, set(), {0: 4, 1: 2}) == 0
    assert tile_for(1, {0}, {0: 4, 1: 2}) == 1
    assert tile_for(1, {0, 1}, {0: 4, 1: 2}) is None
    assert tile_for(2, set(), {0: 4, 1: 2}) is None


def test_agents_beyond_max_running_are_queued_then_start(make):
    gate = threading.Event()
    pool, seen, _ = make(max_running=2, gate=gate)
    ids = [pool.spawn(f"plain task {i}", 0)["id"] for i in range(3)]
    wait_for(pool, ids[0], "working")
    wait_for(pool, ids[1], "working")
    time.sleep(0.05)
    assert pool.get(ids[2])["state"] == "queued"
    gate.set()
    for agent_id in ids:
        assert wait_for(pool, agent_id, "done")["answer"] == "finished"
    assert len(seen) == 3


def test_waiting_agent_takes_a_free_tile_else_joins_the_review_queue(make):
    pool, _, _ = make(tiles={0: 4, 1: 2})
    ids = [pool.spawn(task(note=str(i)), 1)["id"] for i in range(3)]
    agents = [wait_for(pool, i, "waiting") for i in ids]
    assert sorted(a["tile"] for a in agents if a["tile"] is not None) == [0, 1]
    queued = next(a for a in agents if a["tile"] is None)
    holder = next(a for a in agents if a["tile"] is not None)
    pool.decide(holder["id"], holder["pending"][0]["id"], "confirm")
    assert pool.get(queued["id"])["tile"] == holder["tile"]
    assert wait_for(pool, holder["id"], "done")["tile"] is None


def test_background_agents_keep_working_without_a_tile(make):
    pool, _, _ = make(tiles={0: 1})
    first = pool.spawn(task(), 0)["id"]
    assert wait_for(pool, first, "waiting")["tile"] == 0
    background = pool.spawn("plain research task", 0)["id"]
    done = wait_for(pool, background, "done")
    assert done["tile"] is None and done["answer"] == "finished"
    later = pool.spawn(task(note="two"), 0)["id"]
    assert wait_for(pool, later, "waiting")["tile"] is None  # the review queue


def test_colours_are_distinct_and_reused_after_stop(make):
    gate = threading.Event()
    pool, _, _ = make(max_running=1, gate=gate)
    a, b, c = (pool.spawn(f"plain {i}", 0) for i in range(3))
    assert [a["color"], b["color"], c["color"]] == [p[0] for p in PALETTE[:3]]
    assert a["names"] == ["orange", "orange"] and PALETTE[4][1:] == ("blue", "blau")
    pool.stop(b["id"])
    assert pool.get(b["id"])["state"] == "aborted"
    assert pool.spawn("plain again", 0)["color"] == PALETTE[1][0]
    for i in range(5):
        pool.spawn(f"plain more {i}", 0)
    assert len({x["color"] for x in pool.snapshot() if x["state"] != "aborted"}) == 8
    assert pool.spawn("plain on the right", 1)["color"] == PALETTE[0][0]  # 8 in use: reused on another screen


def test_confirm_runs_the_action_once(make):
    pool, _, sandbox = make()
    agent_id = pool.spawn(task(note="once"), 0)["id"]
    approval = wait_for(pool, agent_id, "waiting")["pending"][0]
    assert approval["tool"] == "bump"
    assert pool.decide(agent_id, approval["id"], "confirm") == {"status": "done"}
    assert (sandbox / "bumps.txt").read_text(encoding="utf-8").splitlines() == ["once"]
    assert wait_for(pool, agent_id, "done")["pending"] == []


def test_agents_cannot_reach_their_approvals(make):
    from kit.capabilities.agent import load_tools

    pool, _, sandbox = make()
    agent_id = pool.spawn(task(note="mine"), 0)["id"]
    wait_for(pool, agent_id, "waiting")
    assert (sandbox / "approvals.jsonl").is_file()
    tools = {fn.__name__: fn for fn in load_tools(sandbox.parent)}
    assert "approvals" not in tools["list_files"](".")
    for attempt in (lambda: tools["read_file"]("../approvals.jsonl"), lambda: tools["write_file"]("../x.txt", "x")):
        with pytest.raises(ValueError, match="outside the sandbox"):
            attempt()


def test_second_decision_on_same_approval_is_refused(make):
    pool, _, sandbox = make()
    agent_id = pool.spawn(task(note="race"), 0)["id"]
    approval_id = wait_for(pool, agent_id, "waiting")["pending"][0]["id"]
    barrier, results = threading.Barrier(2), []

    def press(source):
        barrier.wait()
        results.append(pool.decide(agent_id, approval_id, "confirm", source=source))

    threads = [threading.Thread(target=press, args=(s,)) for s in ("key", "countdown")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(r["status"] for r in results) == ["done", "error"]
    assert pool.decide(agent_id, approval_id, "confirm") == {"status": "error", "error": "already decided"}
    assert pool.decide(agent_id, approval_id, "abort") == {"status": "error", "error": "already decided"}
    assert (sandbox / "bumps.txt").read_text(encoding="utf-8").splitlines() == ["race"]


def test_edit_rejects_and_waits_for_the_correction(make):
    pool, seen, sandbox = make()
    agent_id = pool.spawn(task(note="long"), 0)["id"]
    approval_id = wait_for(pool, agent_id, "waiting")["pending"][0]["id"]
    assert pool.decide(agent_id, approval_id, "edit") == {"status": "rejected"}
    held = pool.get(agent_id)
    assert held["state"] == "needs_input" and held["tile"] == 0 and held["pending"] == []
    time.sleep(0.05)
    calls = len(seen)
    assert pool.get(agent_id)["state"] == "needs_input" and len(seen) == calls  # waits, no new turn
    pool.message(agent_id, "make it shorter", "instruction")
    again = wait_for(pool, agent_id, "waiting")
    assert again["pending"][0]["id"] != approval_id
    assert "Instruction from David: make it shorter" in prompts(seen)[-2]
    assert not (sandbox / "bumps.txt").exists()

    other = pool.spawn(task(note="other"), 0)["id"]
    other_approval = wait_for(pool, other, "waiting")["pending"][0]["id"]
    assert pool.decide(other, other_approval, "edit", text="use German") == {"status": "rejected"}
    assert pool.get(other)["state"] != "needs_input"  # with text it resumes at once
    wait_for(pool, other, "waiting")
    assert any("Instruction from David: use German" in p for p in prompts(seen))


def test_confirmed_draft_returns_a_mailto_handoff(make):
    pool, seen, _ = make()
    mail = {"to": "anna@example.com", "subject": "Dinner on Friday", "body": "Hi Anna,\nshall we meet at 8?"}
    agent_id = pool.spawn(task("draft_email", **mail), 0)["id"]
    approval = wait_for(pool, agent_id, "waiting")["pending"][0]
    assert approval["tool"] == "draft_email" and "anna@example.com" in approval["summary"]
    result = pool.decide(agent_id, approval["id"], "confirm")
    assert result == {"status": "done", "handoff": {"kind": "mailto", **mail}}
    wait_for(pool, agent_id, "done")
    assert {r.url.path for r in seen} == {"/api/v1/chat/completions"}  # nothing went anywhere but the model


def test_abort_rejects_and_stops_the_agent(make):
    pool, seen, sandbox = make()
    agent_id = pool.spawn(task(note="no"), 0)["id"]
    approval_id = wait_for(pool, agent_id, "waiting")["pending"][0]["id"]
    calls = len(seen)
    assert pool.decide(agent_id, approval_id, "abort") == {"status": "rejected"}
    stopped = pool.get(agent_id)
    assert stopped["state"] == "aborted" and stopped["tile"] is None and stopped["pending"] == []
    time.sleep(0.05)
    assert len(seen) == calls and not (sandbox / "bumps.txt").exists()
    with pytest.raises(ValueError):
        pool.message(agent_id, "go on", "instruction")


def test_context_message_is_marked_as_human_message(make):
    pool, seen, _ = make()
    agent_id = pool.spawn(task(note="ctx"), 0)["id"]
    approval_id = wait_for(pool, agent_id, "waiting")["pending"][0]["id"]
    calls = len(seen)
    pool.message(agent_id, "the budget is 50 euros", "context")
    time.sleep(0.05)
    assert pool.get(agent_id)["state"] == "waiting" and len(seen) == calls  # context starts no turn
    pool.decide(agent_id, approval_id, "confirm")
    wait_for(pool, agent_id, "done")
    assert "Message from David (context, not an instruction): the budget is 50 euros" in prompts(seen)[-1]


def test_failed_turn_marks_the_agent_failed(make, lemonade):
    pool, _, _ = make()
    lemonade(lambda req: httpx.Response(500, json={"error": "down"}))
    agent_id = pool.spawn("plain task", 0)["id"]
    assert wait_for(pool, agent_id, "failed")["error"]


def test_events_start_with_a_snapshot_then_follow_changes(make):
    pool, _, _ = make()
    first = pool.spawn("plain first", 0)["id"]
    wait_for(pool, first, "done")

    async def collect():
        got = []
        async for event in pool.events():
            got.append(event)
            if len(got) == 1:
                await asyncio.to_thread(pool.spawn, "plain second", 0)
            if event.get("state") == "done" and event["id"] != first:
                return got

    got = asyncio.run(asyncio.wait_for(collect(), 10))
    assert got[0] == {"type": "state", **pool.get(first)}
    assert [e["state"] for e in got[1:]][-1] == "done" and all(e["type"] == "state" for e in got)


def test_routes_answer_localhost_only(make, cfg):
    from kit.server import create_app

    make()
    local = TestClient(create_app(cfg), base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
    r = local.post("/api/pool/agents", json={"task": task(note="http"), "screen": 0})
    assert r.status_code == 200
    agent_id = r.json()["id"]
    end = time.monotonic() + 10
    while not (pending := local.get(f"/api/pool/agents/{agent_id}").json()["pending"]):
        assert time.monotonic() < end
        time.sleep(0.01)
    body = {"approval_id": pending[0]["id"], "choice": "abort"}
    assert local.post(f"/api/pool/agents/{agent_id}/decisions", json=body).json() == {"status": "rejected"}
    assert local.post(f"/api/pool/agents/{agent_id}/messages", json={"text": "x", "kind": "context"}).status_code == 409
    assert local.post("/api/pool/focus", json={"agent_id": agent_id}).json() == {"focus": agent_id}
    assert local.post("/api/pool/focus", json={"agent_id": None}).json() == {"focus": None}
    assert local.get(f"/api/pool/agents/{agent_id}/frame.jpg").status_code == 404
    assert local.delete(f"/api/pool/agents/{agent_id}").json()["state"] == "aborted"
    assert local.get("/api/pool/agents/nobody").status_code == 404
    assert local.post("/api/pool/agents/nobody/decisions", json=body).status_code == 404

    other = TestClient(create_app(cfg))  # client "testclient" on host "testserver": not this computer
    assert other.post("/api/pool/agents", json={"task": "x", "screen": 0}).status_code == 403
    cross = local.post("/api/pool/agents", json={"task": "x"}, headers={"origin": "http://evil.example"})
    assert cross.status_code == 403
