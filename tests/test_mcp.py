"""MCP both ways: config.yaml servers become tools, and `python -m kit.mcp_tools` serves the kit's tools.

The server side is tested for real: the kit's own MCP server runs as a stdio subprocess (no network)."""

import sys
from pathlib import Path

import pytest
import yaml
from test_agent import scripted, tool_call_reply

from conftest import chat_completion, make_app
from kit import mcp_tools, toolbox
from kit.apps import RunRequest, load_app
from kit.capabilities import agent

REPO = Path(__file__).resolve().parents[1]


def use_servers(cfg, servers) -> None:
    path = Path(cfg.root) / "config.yaml"
    spec = yaml.safe_load(path.read_text())
    spec["mcp_servers"] = servers
    path.write_text(yaml.safe_dump(spec))


def kit_server(**extra) -> dict:
    return {"command": sys.executable, "args": ["-m", "kit.mcp_tools"], "cwd": str(REPO), **extra}


def test_no_servers_by_default(cfg):
    assert mcp_tools.servers(cfg) == {}
    with mcp_tools.connected(cfg) as (tools, failed):
        assert tools == [] and failed == {}


@pytest.mark.parametrize(
    ("servers", "msg"),
    [
        (["kit"], "must map a name"),
        ({"a": {"args": []}}, "needs a command"),
        ({"a": {"command": "x", "args": "-m kit"}}, "list of strings"),
        ({"a": {"command": "x", "env": ["A=1"]}}, "map names"),
        ({"a": {"command": "x", "tools": "calculate"}}, "list of tool names"),
        ({f"s{i}": {"command": "x"} for i in range(9)}, "at most 8"),
    ],
)
def test_bad_config_is_explained(cfg, servers, msg):
    use_servers(cfg, servers)
    with pytest.raises(ValueError, match=msg):
        mcp_tools.servers(cfg)
    with mcp_tools.connected(cfg) as (tools, failed):  # a run goes on without MCP tools
        assert tools == [] and msg in failed["config.yaml"]


def test_server_spec_defaults(cfg):
    use_servers(cfg, {"kit": {"command": "python", "args": ["-m", 1]}})
    assert mcp_tools.servers(cfg) == {
        "kit": {"command": "python", "args": ["-m", "1"], "env": {}, "tools": None, "cwd": str(cfg.root)}
    }


def test_schema_from_mcp_tool_is_used_as_is():
    def fn(**kw):
        return ""

    fn.__tool_schema__ = {"name": "kit_calculate", "description": "[MCP kit] math", "parameters": {"type": "object"}}
    assert agent.tool_schema(fn) == {"type": "function", "function": fn.__tool_schema__}


def test_kit_server_tools_over_stdio(cfg):
    use_servers(cfg, {"kit": kit_server(), "broken": {"command": str(REPO / "no-such-program")}})
    with mcp_tools.connected(cfg) as (tools, failed):
        by_name = {fn.__name__: fn for fn in tools}
        assert {"kit_calculate", "kit_days_until", "kit_ask_local_model", "kit_list_local_models"} <= set(by_name)
        assert "could not start" in failed["broken"]
        calc = by_name["kit_calculate"]
        schema = agent.tool_schema(calc)["function"]
        assert schema["description"].startswith("[MCP kit] ")
        assert "expression" in schema["parameters"]["properties"]
        assert calc(expression="0.17 * 2340") == "0.17 * 2340 = 397.8"
        with pytest.raises(ValueError, match="not allowed in a calculation"):
            calc(expression="__import__('os')")
        assert "2027-01-01" in by_name["kit_add_days"](date="2026-12-31", days=1)


def test_tools_allowlist(cfg):
    use_servers(cfg, {"kit": kit_server(tools=["calculate"])})
    with mcp_tools.connected(cfg) as (tools, failed):
        assert [fn.__name__ for fn in tools] == ["kit_calculate"] and failed == {}


def test_toolbox_run_calls_an_mcp_tool(cfg, lemonade):
    use_servers(cfg, {"kit": kit_server(tools=["calculate"]), "broken": {"command": str(REPO / "nope")}})
    make_app(cfg.root, "alpha", prompts={"system": "You are Alpha. {{input}}"})
    seen = lemonade(
        scripted(
            tool_call_reply("kit_calculate", {"expression": "6 * 7"}),
            chat_completion("It is 42."),
        )
    )
    r = toolbox.run(cfg, load_app(cfg.root, "alpha"), RunRequest(input="6 times 7?", tools=True))
    assert r.text == "It is 42."
    assert r.data["steps"][0]["tool"] == "kit_calculate" and r.data["steps"][0]["result"] == "6 * 7 = 42"
    assert "kit_calculate" in r.data["toolbox"] and "broken" in r.data["mcp_errors"]
    assert '"kit_calculate"' in seen[0].content.decode()


def test_info_lists_the_servers(cfg):
    use_servers(cfg, {"kit": kit_server()})
    mcp = next(t for t in toolbox.info(cfg, load_app(cfg.root, make_app(cfg.root, "beta").name))["tools"]
               if t["name"] == "mcp")  # fmt: skip
    assert mcp["about"] == "MCP servers: kit" and mcp["needs"] is None


def test_help_goes_to_stderr(capsys):
    assert mcp_tools.main(["--help"]) == 0
    out = capsys.readouterr()
    assert out.out == "" and "python -m kit.mcp_tools" in out.err
    assert mcp_tools.main(["--bogus"]) == 2
