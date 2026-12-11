"""kit/activity.py and the agent's activity log (app.yaml `activity: true`). Lemonade is faked."""

from __future__ import annotations

import pytest

from kit import activity
from kit.apps import RunRequest, load_app
from kit.capabilities import agent
from tests.conftest import chat_completion, make_app
from tests.test_agent import scripted, tool_call_reply


def test_record_and_recent_newest_first(cfg):
    assert activity.recent(cfg, "hb") == []
    first = activity.record(cfg, "hb", {"tool": "a", "args": {}, "result": "x" * 1000, "status": "ok"})
    activity.record(cfg, "hb", {"tool": "b", "args": {"body": "y" * 1000, "n": 3}, "result": {"k": 1}})
    assert first["time"] and first["result"].endswith("…") and len(first["result"]) == activity.RESULT_HEAD + 1
    events = activity.recent(cfg, "hb")
    assert [e["tool"] for e in events] == ["b", "a"]
    assert events[0]["result"] == '{"k": 1}' and events[0]["args"]["n"] == 3
    assert len(events[0]["args"]["body"]) == activity.ARG_HEAD + 1
    assert [e["tool"] for e in activity.recent(cfg, "hb", limit=1)] == ["b"]
    assert (cfg.root / "runs" / "activity" / "hb.jsonl").is_file()


def test_broken_lines_are_skipped_and_bad_names_refused(cfg):
    path = cfg.root / "runs" / "activity" / "hb.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text('{"tool": "ok"}\nnot json\n[1]\n\n')
    assert activity.recent(cfg, "hb") == [{"tool": "ok"}]
    with pytest.raises(ValueError):
        activity.record(cfg, "../evil", {"tool": "x"})


def test_record_never_raises_on_a_disk_error(cfg):
    (cfg.root / "runs").write_text("a file where the folder should be")
    stored = activity.record(cfg, "hb", {"tool": "x", "status": "ok"})
    assert stored["tool"] == "x"


def add(a: int, b: int) -> int:
    """Add two numbers.

    Args:
        a: first
        b: second
    """
    return a + b


def boom(name: str) -> str:
    """Always fails.

    Args:
        name: anything
    """
    raise ValueError(f"cannot touch {name}")


def test_agent_logs_every_tool_call_when_activity_is_on(root, cfg, lemonade, monkeypatch):
    make_app(root, "hb", entry="agent", agent_backend="openai", activity=True)
    monkeypatch.setattr(agent, "load_tools", lambda _dir: [add, boom])
    lemonade(
        scripted(
            tool_call_reply("add", {"a": 2, "b": 3}),
            tool_call_reply("boom", {"name": "x"}, "call_2"),
            chat_completion("5, and boom failed."),
        )
    )
    r = agent.run(cfg, load_app(root, "hb"), RunRequest(input="add 2 and 3"))
    assert r.data["steps"][0]["result"] == "5" and r.data["steps"][1]["result"] == "error: cannot touch x"
    log = activity.recent(cfg, "hb")
    assert [(e["tool"], e["status"], e["result"]) for e in log] == [
        ("boom", "error", "error: cannot touch x"),
        ("add", "ok", "5"),
    ]
    assert log[1]["args"] == {"a": 2, "b": 3} and log[1]["risk"] is None


def test_without_activity_or_risks_the_tools_are_untouched(root, cfg, lemonade, monkeypatch):
    make_app(root, "plain", entry="agent", agent_backend="openai")
    app = load_app(root, "plain")
    wrapped, filed = agent.guard_tools(cfg, app, [add, boom], "x")
    assert wrapped == [add, boom] and filed == []
    monkeypatch.setattr(agent, "load_tools", lambda _dir: [add])
    lemonade(scripted(tool_call_reply("add", {"a": 1, "b": 1}), chat_completion("2")))
    assert agent.run(cfg, app, RunRequest(input="1+1")).text == "2"
    assert activity.recent(cfg, "plain") == []


def test_wrapped_tool_keeps_its_schema(root, cfg):
    make_app(root, "hb", entry="agent", activity=True)
    (wrapped,), _ = agent.guard_tools(cfg, load_app(root, "hb"), [add], "x")
    assert wrapped is not add and agent.tool_schema(wrapped) == agent.tool_schema(add)
