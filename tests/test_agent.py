import json
import os
import sys

import httpx
import pytest

from conftest import chat_completion
from kit.capabilities import agent


def sample_tool(path: str, limit: int = 10, deep: bool = False, ratio: float = 0.5) -> str:
    """List things in a folder.

    Args:
        path: folder to look in
        limit: how many entries at most
    """
    return f"{path}:{limit}:{deep}:{ratio}"


def boom(name: str) -> str:
    """Always fails."""
    raise ValueError(f"cannot touch {name}")


def tool_call_reply(name: str, args: dict, call_id: str = "call_1") -> dict:
    body = chat_completion("")
    body["choices"][0]["message"] = {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}],
    }
    body["choices"][0]["finish_reason"] = "tool_calls"
    return body


def scripted(*replies):
    """A fake Lemonade that answers each chat request with the next scripted reply."""
    queue = list(replies)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=queue.pop(0) if len(queue) > 1 else queue[0])

    return handler


def test_tool_schema_from_signature():
    s = agent.tool_schema(sample_tool)
    assert s["type"] == "function"
    fn = s["function"]
    assert fn["name"] == "sample_tool"
    assert fn["description"] == "List things in a folder."
    props = fn["parameters"]["properties"]
    assert props["path"] == {"type": "string", "description": "folder to look in"}
    assert props["limit"]["type"] == "integer" and props["limit"]["description"] == "how many entries at most"
    assert props["deep"]["type"] == "boolean"
    assert props["ratio"]["type"] == "number"
    assert fn["parameters"]["required"] == ["path"]


def test_openai_loop_calls_tool_then_answers(cfg, lemonade):
    seen = lemonade(
        scripted(tool_call_reply("sample_tool", {"path": "docs", "limit": 3}), chat_completion("Found it."))
    )
    r = agent.run_openai(cfg, "be helpful", [sample_tool], "what is in docs?")
    assert r.text == "Found it."
    assert r.data["backend"] == "openai"
    assert r.data["steps"] == [
        {"tool": "sample_tool", "args": {"path": "docs", "limit": 3}, "result": "docs:3:False:0.5"}
    ]
    second = json.loads(seen[1].content)
    assert second["messages"][-1] == {"role": "tool", "tool_call_id": "call_1", "content": "docs:3:False:0.5"}
    assert json.loads(seen[0].content)["tools"][0]["function"]["name"] == "sample_tool"


def test_max_steps_stops(cfg, lemonade):
    seen = lemonade(scripted(tool_call_reply("sample_tool", {"path": "x"})))  # the model never stops calling
    r = agent.run_openai(cfg, "sys", [sample_tool], "loop forever", max_steps=3)
    assert len(r.data["steps"]) == 3
    assert r.data["max_steps_reached"] is True
    assert "3 steps" in r.text
    assert len(seen) == 3


def test_tool_error_returned_to_model(cfg, lemonade):
    seen = lemonade(scripted(tool_call_reply("boom", {"name": "a.txt"}), chat_completion("That failed, sorry.")))
    r = agent.run_openai(cfg, "sys", [boom], "do it")
    assert r.text == "That failed, sorry."
    assert r.data["steps"][0]["result"] == "error: cannot touch a.txt"
    assert json.loads(seen[1].content)["messages"][-1]["content"] == "error: cannot touch a.txt"


def test_unknown_tool_and_bad_args_go_back_as_errors(cfg, lemonade):
    lemonade(
        scripted(tool_call_reply("nope", {}), tool_call_reply("sample_tool", {"wrong": 1}, "c2"), chat_completion("ok"))
    )
    r = agent.run_openai(cfg, "sys", [sample_tool], "x")
    assert r.data["steps"][0]["result"].startswith("error: unknown tool 'nope'")
    assert r.data["steps"][1]["result"].startswith("error:")


@pytest.fixture
def desk_tools(tmp_path, monkeypatch):
    """Load apps/desk-agent/tools.py with its sandbox pointed at a temp folder."""
    tools = agent.load_tools(agent.ROOT / "apps" / "desk-agent")
    module = sys.modules[tools[0].__module__]
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    monkeypatch.setattr(module, "SANDBOX", sandbox)
    return module, sandbox


def test_safe_path_rejects_parent_absolute_and_symlink(desk_tools, tmp_path):
    module, sandbox = desk_tools
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret")
    (sandbox / "ok.txt").write_text("fine")
    os.symlink(outside, sandbox / "link.txt")
    os.symlink(tmp_path, sandbox / "escape-dir")

    assert module.safe_path("ok.txt") == (sandbox / "ok.txt").resolve()
    for bad in ("../secret.txt", str(outside), "link.txt", "escape-dir/secret.txt", "sub/../../secret.txt"):
        with pytest.raises(ValueError):
            module.safe_path(bad)
    # Through the tools: refused, and nothing outside the sandbox is touched.
    with pytest.raises(ValueError):
        module.write_file("../evil.txt", "x")
    with pytest.raises(ValueError):
        module.move_file("ok.txt", "../moved.txt")
    with pytest.raises(ValueError):
        module.read_file("link.txt")
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "moved.txt").exists()
    assert outside.read_text() == "top secret"


def test_desk_tools_work_inside_sandbox(desk_tools):
    module, sandbox = desk_tools
    module.write_file("notes/todo.txt", "buy milk")
    assert "notes/" in module.list_files(".")
    assert module.read_file("notes/todo.txt") == "buy milk"
    module.move_file("notes/todo.txt", "done/todo.txt")
    assert (sandbox / "done" / "todo.txt").read_text() == "buy milk"
    (sandbox / "big.txt").write_text("x" * 30_000)
    assert "truncated" in module.read_file("big.txt")


def test_gaia_runs_app_tools_that_share_a_gated_name():
    """GAIA gates `write_file` by name and denies it with nobody to approve: the app's own tool must not be."""
    base = pytest.importorskip("gaia.agents.base")

    def write_file(path: str, content: str) -> str:
        """Write a file."""
        return "ok"

    kit_agent = agent.gaia_agent_class(base.Agent, base.tool, "sys", [write_file, sample_tool])
    gated = kit_agent.confirmation_required_tools()
    assert "write_file" in base.Agent.confirmation_required_tools()  # GAIA does gate the name
    assert "write_file" not in gated
    assert "run_shell_command" in gated  # GAIA's own dangerous tools stay gated


def hide_gaia(monkeypatch):
    """Make `import gaia...` raise ImportError, even when another test in this worker already imported GAIA's
    submodules (hiding only "gaia" leaves gaia.agents.base importable from the cache)."""
    for name in [m for m in sys.modules if m == "gaia" or m.startswith("gaia.")] + ["gaia"]:
        monkeypatch.setitem(sys.modules, name, None)


def test_auto_falls_back_when_gaia_missing(cfg, lemonade, monkeypatch):
    hide_gaia(monkeypatch)
    lemonade(scripted(chat_completion("No tools needed.")))
    r = agent.run_agent(cfg, "sys", [sample_tool], "hi", backend="auto")
    assert r.data["backend"] == "openai"
    assert "gaia" in r.data["fallback_reason"].lower()


def test_auto_falls_back_when_gaia_run_fails(cfg, lemonade, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("GAIA tool parsing failed")

    monkeypatch.setattr(agent, "run_gaia", broken)
    lemonade(scripted(chat_completion("Plain loop answer.")))
    r = agent.run_agent(cfg, "sys", [sample_tool], "hi", backend="auto")
    assert r.text == "Plain loop answer."
    assert "GAIA tool parsing failed" in r.data["fallback_reason"]


def test_backend_gaia_does_not_fall_back(cfg, monkeypatch):
    hide_gaia(monkeypatch)
    with pytest.raises(ValueError, match="GAIA"):
        agent.run_agent(cfg, "sys", [sample_tool], "hi", backend="gaia")


def test_text_tool_call_is_recognised():
    tools = {"make_image": sample_tool, "calculate": sample_tool}
    assert agent.text_tool_call('make_image({"description": "a cat"})', tools) == (
        "make_image",
        '{"description": "a cat"}',
    )
    assert agent.text_tool_call('```\ncalculate({"expression": "2+2"})\n```', tools)[0] == "calculate"
    tagged = '<tool_call>\n{"name": "calculate", "arguments": {"expression": "1+1"}}\n</tool_call>'
    assert agent.text_tool_call(tagged, tools) == ("calculate", '{"expression": "1+1"}')
    bare = '{ "name": "calculate", "arguments": {} }'
    assert agent.text_tool_call(bare, tools) == ("calculate", "{}")
    assert agent.text_tool_call('```json\n{"name": "calculate", "arguments": {}}\n```', tools)[0] == "calculate"
    # normal answers, unknown tools and broken JSON stay answers
    assert agent.text_tool_call('{"name": "rm_rf", "arguments": {}}', tools) is None
    assert agent.text_tool_call('{"answer": 4}', tools) is None
    assert agent.text_tool_call("The answer is 4.", tools) is None
    assert agent.text_tool_call('rm_rf({"path": "/"})', tools) is None
    assert agent.text_tool_call("calculate({not json})", tools) is None
    assert agent.text_tool_call('I would call calculate({"expression": "2"}) here.', tools) is None


def test_openai_loop_runs_a_call_written_as_text(cfg, lemonade):
    written = chat_completion('sample_tool({"path": "docs"})')
    seen = lemonade(scripted(written, chat_completion("done")))
    r = agent.run_openai(cfg, "sys", [sample_tool], "go")
    assert r.text == "done"
    assert r.data["steps"] == [{"tool": "sample_tool", "args": {"path": "docs"}, "result": "docs:10:False:0.5"}]
    assert r.data["text_tool_calls"] == 1
    second = json.loads(seen[1].content)["messages"]
    assert second[2]["tool_calls"][0]["function"]["name"] == "sample_tool" and second[2]["content"] == ""
    assert second[3] == {"role": "tool", "tool_call_id": "text_call_1", "content": "docs:10:False:0.5"}
