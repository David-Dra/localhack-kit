"""MCP (Model Context Protocol) both ways, with the official SDK (mcp 2.x).

In: tools from MCP servers become 🛠 tools in every app. List them in config.yaml (none by default):

    mcp_servers:
      kit:                                   # the name; its tools are called kit_<tool> by the model
        command: .venv/bin/python            # started as a subprocess per request, spoken to over stdin/stdout
        args: [-m, kit.mcp_tools]
        tools: [calculate, days_until]       # optional: only these tools of that server
        env: {SOME_VAR: value}               # optional, on top of a minimal environment

  A server is a program with your rights: only list ones you trust, like any other dependency. Its tools run
  inside the same loop as the toolbox tools (kit/toolbox.py, "mcp" in the tool list, ⚙ Settings can turn it off).

Out: `python -m kit.mcp_tools` serves the kit's tools over stdio to any MCP client (a coding agent, GAIA, an IDE):
calculate, convert_units, current_time, days_until, add_days, plus ask_local_model / list_local_models that
answer with the models in Lemonade on this machine. The offline guard is on in that process, as in `python -m kit`.
Register it as a stdio server: command /path/to/localhack-kit/.venv/bin/python, args -m kit.mcp_tools.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import json
import re
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import AsyncExitStack, contextmanager
from pathlib import Path

from kit.config import Config, _read_yaml

START_TIMEOUT_S = 30.0  # all servers started and their tools listed
CALL_TIMEOUT_S = 120.0
MAX_RESULT_CHARS = 8000
MAX_SERVERS = 8
_NAME = re.compile(r"[^A-Za-z0-9_-]")


# ---------- in: MCP servers -> tools ----------
def servers(cfg: Config) -> dict[str, dict]:
    """config.yaml `mcp_servers:`, checked. {} when there are none."""
    raw = _read_yaml(Path(cfg.root) / "config.yaml").get("mcp_servers") or {}
    if not isinstance(raw, dict):
        raise ValueError("config.yaml mcp_servers: must map a name to {command, args}")
    if len(raw) > MAX_SERVERS:
        raise ValueError(f"config.yaml mcp_servers: at most {MAX_SERVERS} servers")
    out = {}
    for name, spec in raw.items():
        where = f"config.yaml mcp_servers.{name}"
        if not isinstance(spec, dict) or not isinstance(spec.get("command"), str) or not spec["command"].strip():
            raise ValueError(f"{where}: needs a command")
        args = spec.get("args") or []
        env = spec.get("env") or {}
        only = spec.get("tools")
        if not isinstance(args, list) or not all(isinstance(a, str | int | float) for a in args):
            raise ValueError(f"{where}.args: must be a list of strings")
        if not isinstance(env, dict):
            raise ValueError(f"{where}.env: must map names to values")
        if only is not None and not (isinstance(only, list) and all(isinstance(t, str) for t in only)):
            raise ValueError(f"{where}.tools: must be a list of tool names")
        out[str(name)] = {
            "command": spec["command"],
            "args": [str(a) for a in args],
            "env": {str(k): str(v) for k, v in env.items()},
            "tools": only,
            "cwd": str(spec.get("cwd") or cfg.root),
        }
    return out


def _text(result) -> str:
    parts = [c.text for c in result.content or [] if getattr(c, "text", None)]
    if not parts and getattr(result, "structured_content", None) is not None:
        parts = [json.dumps(result.structured_content, ensure_ascii=False)]
    text = "\n".join(parts) or "(no text)"
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + "\n(cut)"


def _wrap(server: str, client, tool, loop: asyncio.AbstractEventLoop) -> Callable:
    def call(**arguments) -> str:
        fut = asyncio.run_coroutine_threadsafe(client.call_tool(tool.name, arguments), loop)
        try:
            result = fut.result(CALL_TIMEOUT_S)
        except concurrent.futures.TimeoutError as e:
            fut.cancel()
            raise ValueError(f"{server} took longer than {CALL_TIMEOUT_S:.0f} s") from e
        if result.is_error:
            raise ValueError(_text(result))
        return _text(result)

    call.__name__ = _NAME.sub("_", f"{server}_{tool.name}")[:64]
    call.__doc__ = tool.description or ""
    schema = tool.input_schema if isinstance(tool.input_schema, dict) else {}
    call.__tool_schema__ = {  # read by kit/capabilities/agent.tool_schema instead of the signature
        "name": call.__name__,
        "description": f"[MCP {server}] {(tool.description or tool.name).strip()}"[:1000],
        "parameters": {"type": "object", "properties": {}, **schema},
    }
    return call


@contextmanager
def connected(cfg: Config) -> Iterator[tuple[list[Callable], dict[str, str]]]:
    """Start every configured server, yield (tools, {server: error}), stop them all afterwards.

    The SDK is async; the agent loop is not. The servers live in one task on a private event loop in a thread, and
    each tool call is sent to that loop. Opening and closing happen in that same task (anyio requires it)."""
    try:
        specs = servers(cfg)
    except ValueError as e:  # a typo in config.yaml must not stop the other tools
        yield [], {"config.yaml": str(e)}
        return
    if not specs:
        yield [], {}
        return
    from mcp import Client, StdioServerParameters

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="mcp", daemon=True)
    thread.start()
    ready: concurrent.futures.Future = concurrent.futures.Future()
    stop = asyncio.Event()

    async def hold() -> None:
        failed: dict[str, str] = {}
        opened = []
        async with AsyncExitStack() as stack:
            for name, spec in specs.items():
                params = StdioServerParameters(
                    command=spec["command"], args=spec["args"], env=spec["env"] or None, cwd=spec["cwd"]
                )
                try:
                    client = await stack.enter_async_context(Client(params, read_timeout_seconds=CALL_TIMEOUT_S))
                    tools = (await client.list_tools()).tools
                except Exception as e:  # noqa: BLE001 - one broken server must not take the others down
                    failed[name] = f"could not start: {e}"
                    continue
                only = spec["tools"]
                opened += [(name, client, t) for t in tools if only is None or t.name in only]
            if not ready.done():
                ready.set_result((opened, failed))
            await stop.wait()

    holder = asyncio.run_coroutine_threadsafe(hold(), loop)
    try:
        try:
            opened, failed = ready.result(START_TIMEOUT_S)
        except concurrent.futures.TimeoutError:
            opened, failed = [], {n: f"did not start within {START_TIMEOUT_S:.0f} s" for n in specs}
        yield [_wrap(name, client, tool, loop) for name, client, tool in opened], failed
    finally:
        loop.call_soon_threadsafe(stop.set)
        try:
            holder.result(15)
        except Exception:  # noqa: BLE001 - shutting down: a server that died on its own is fine
            holder.cancel()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)


# ---------- out: the kit's tools as an MCP server ----------
def _explained(fn: Callable) -> Callable:
    """The kit's tools raise ValueError with a reason for the model; the SDK hides any other exception's text."""
    from mcp.server.mcpserver.exceptions import ToolError

    @functools.wraps(fn)
    def tool(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as e:
            raise ToolError(str(e)) from None

    return tool


def build_server():
    from mcp.server.mcpserver import MCPServer

    from kit import llm, toolbox
    from kit.config import load_config

    server = MCPServer(
        "localhack-kit",
        instructions="Exact math, units and dates, and questions for the AI models running locally in Lemonade.",
        log_level="WARNING",
    )
    for fn in toolbox.BASIC:
        server.tool()(_explained(fn))

    def ask_local_model(question: str, model: str = "") -> str:
        """Ask an AI model that runs on this computer (Lemonade). Nothing leaves the machine.

        Args:
            question: the full question or task
            model: a model name from list_local_models; empty uses the kit's chat model
        """
        cfg = load_config()
        r = llm.chat(cfg, [{"role": "user", "content": str(question)}], model=model or None)
        return f"{r.text}\n\n({r.model}, {r.ms} ms)"

    def list_local_models() -> str:
        """The models downloaded in Lemonade on this computer, with what each can do."""
        info = llm.downloaded_model_info(load_config())
        return "\n".join(f"{m['id']}: {', '.join(m['labels'] or [])}" for m in info) or "no models downloaded"

    server.tool()(_explained(ask_local_model))
    server.tool()(_explained(list_local_models))
    return server


def main(argv: list[str] | None = None) -> int:
    from kit import offline
    from kit.config import load_config

    args = sys.argv[1:] if argv is None else argv
    if args:  # stdout is the protocol channel, so help goes to stderr
        print(__doc__, file=sys.stderr)
        return 0 if args[0] in ("-h", "--help") else 2
    if offline.wanted():
        offline.install(load_config().lemonade_url)
    build_server().run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
