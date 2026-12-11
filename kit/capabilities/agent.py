"""agent: an LLM that calls the app's Python tools (apps/<name>/tools.py, a TOOLS list of typed functions).

Two backends run the same tools:
- gaia:   AMD GAIA's Agent class (pip install amd-gaia), pointed at Lemonade.
- openai: a plain OpenAI-style tool-calling loop against Lemonade, no extra dependency.
app.yaml `agent_backend: auto` (default) tries GAIA and falls back to the plain loop if GAIA is missing or its run
fails, so the app code never changes. Tool errors go back to the model as "error: ..." and never crash the loop.

Risk tiers (optional): a tool may carry `fn.risk` = "read" | "prepare" | "act" | "blocked". "act" (leaves the machine
or is hard to undo) never runs inside the loop: the app's approvals.py files an approval request and the model is told
it waits for the user. "blocked" is refused, approved or not. Tools without the attribute run as before.
app.yaml `activity: true` records every tool call in runs/activity/<app>.jsonl (kit/activity.py).
"""

from __future__ import annotations

import functools
import importlib.util
import inspect
import json
import re
import sys
import time
import typing
from collections.abc import Callable
from pathlib import Path

from kit import activity, llm, sandbox
from kit.apps import AppSpec, RunRequest
from kit.config import ROOT, Config
from kit.prompts import render

__all__ = [
    "RISKS",
    "ROOT",
    "guard_tools",
    "load_approvals",
    "load_tools",
    "run",
    "run_agent",
    "run_gaia",
    "run_openai",
    "tool_schema",
]

RISKS = ("read", "prepare", "act", "blocked")

DEFAULT_MAX_STEPS = 8
_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}
_ARG_LINE = re.compile(r"^\s+(\w+)\s*(?:\([^)]*\))?:\s*(.+)$")


# ---------- tools ----------
def load_tools(app_dir: Path) -> list[Callable]:
    """Import apps/<name>/tools.py fresh (edits apply on the next request) and return its TOOLS."""
    path = Path(app_dir) / "tools.py"
    if not path.is_file():
        raise ValueError(f"{Path(app_dir).name} has no tools.py (an agent app needs one with a TOOLS list)")
    mod_name = f"kit_app_tools_{Path(app_dir).name.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    tools = list(getattr(module, "TOOLS", []))
    if not tools:
        raise ValueError(f"{path} defines no TOOLS list")
    return tools


def load_approvals(app_dir: Path):
    """Import apps/<name>/approvals.py fresh, or None when the app has none. It must define
    request(tool, args, request_text) -> dict with at least `id` and `summary`."""
    path = Path(app_dir) / "approvals.py"
    if not path.is_file():
        return None
    mod_name = f"kit_app_approvals_{Path(app_dir).name.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def _bound_args(fn: Callable, args: tuple, kwargs: dict) -> dict:
    try:
        return dict(inspect.signature(fn).bind_partial(*args, **kwargs).arguments)
    except (TypeError, ValueError):
        return dict(kwargs)


def guard_tools(
    cfg: Config, app: AppSpec, tools: list[Callable], request_text: str, approvals=None
) -> tuple[list[Callable], list[dict]]:
    """Wrap the tools that need it: "act" ones file an approval request instead of running, "blocked" ones are
    refused, and with app.yaml `activity: true` every call is logged. Returns (tools, approvals filed this run; the
    list fills while the agent runs). A tool that needs no wrapper is returned as is, so an app without risk tiers
    or activity gets exactly its own functions back."""
    log_on = bool(app.options.get("activity"))
    filed: list[dict] = []

    def log(name: str, args: dict, risk: str | None, result, status: str, **extra) -> None:
        if log_on:
            event = {"tool": name, "args": args, "risk": risk, "result": result, "status": status, **extra}
            activity.record(cfg, app.name, event)

    def wrap(fn: Callable) -> Callable:
        risk = getattr(fn, "risk", None)
        if risk not in ("act", "blocked") and not log_on:
            return fn
        name = fn.__name__

        @functools.wraps(fn)
        def gated(*args, **kwargs):
            call = _bound_args(fn, args, kwargs)
            if risk == "blocked":
                out = f"refused: {name} is blocked in this app and never runs, not even with approval."
                log(name, call, risk, out, "blocked")
                return out
            if risk == "act":
                if approvals is None:
                    out = f"refused: {name} needs the user's approval and this app has no approvals.py."
                    log(name, call, risk, out, "refused")
                    return out
                item = approvals.request(name, call, request_text)
                filed.append(item)
                out = (
                    f"waiting for the user's approval (id {item['id']}): {item.get('summary') or name}. "
                    "Nothing has been done yet. Tell the user it needs their approval; do not call it again."
                )
                log(name, call, risk, out, "pending", approval=item["id"])
                return out
            try:
                value = fn(*args, **kwargs)
            except Exception as e:
                log(name, call, risk, f"error: {e}", "error")
                raise
            log(name, call, risk, _as_text(value), "ok")
            return value

        return gated

    return [wrap(fn) for fn in tools], filed


def _doc_parts(fn: Callable) -> tuple[str, dict[str, str]]:
    doc = inspect.getdoc(fn) or ""
    summary = doc.split("\n\n", 1)[0].replace("\n", " ").strip()
    params, in_args = {}, False
    for line in doc.splitlines():
        if line.strip() in ("Args:", "Arguments:", "Parameters:"):
            in_args = True
            continue
        if in_args:
            m = _ARG_LINE.match(line)
            if m:
                params[m.group(1)] = m.group(2).strip()
            elif line.strip() and not line.startswith(" "):
                in_args = False
    return summary, params


def tool_schema(fn: Callable) -> dict:
    """OpenAI tool schema from the function's signature, type hints and docstring (str, int, float, bool). A tool
    that brings its own JSON schema (an MCP tool, kit/mcp_tools.py) sets `__tool_schema__` and that is used."""
    custom = getattr(fn, "__tool_schema__", None)
    if isinstance(custom, dict):
        return {"type": "function", "function": custom}
    hints = typing.get_type_hints(fn)
    summary, arg_docs = _doc_parts(fn)
    props, required = {}, []
    for name, p in inspect.signature(fn).parameters.items():
        prop = {"type": _JSON_TYPES.get(hints.get(name, str), "string")}
        if name in arg_docs:
            prop["description"] = arg_docs[name]
        props[name] = prop
        if p.default is inspect.Parameter.empty:
            required.append(name)
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": summary,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


def _as_text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _call(by_name: dict[str, Callable], name: str, arguments: str | None) -> tuple[dict, str]:
    """Run one tool call. Returns (parsed args, result text); every failure becomes 'error: ...'."""
    fn = by_name.get(name)
    if fn is None:
        return {}, f"error: unknown tool '{name}' (tools: {', '.join(by_name)})"
    try:
        args = json.loads(arguments or "{}") or {}
        if not isinstance(args, dict):
            raise ValueError("arguments must be a JSON object")
    except (json.JSONDecodeError, ValueError) as e:
        return {}, f"error: could not parse arguments for {name}: {e}"
    try:
        return args, _as_text(fn(**args))
    except Exception as e:  # noqa: BLE001 - the model gets every tool failure as text and can retry
        return args, f"error: {e}"


_WRITTEN_CALL = re.compile(r"^\s*(?:`{1,3}\w*\s*)?(\w+)\s*\(\s*(\{.*\})\s*\)\s*(?:`{1,3})?\s*$", re.DOTALL)
# tagged, fenced or bare: <tool_call>{...}</tool_call>, ```json {...} ```, { "name": "x", "arguments": {} }
_TAGGED_CALL = re.compile(r"^\s*(?:<tool_call>|`{1,3}\w*)?\s*(\{.*\})\s*(?:</tool_call>|`{1,3})?\s*$", re.DOTALL)


def text_tool_call(content: str, by_name: dict[str, Callable]) -> tuple[str, str] | None:
    """A tool call the model wrote as its answer text instead of a real tool call: `make_image({"x": 1})` or
    `<tool_call>{"name": ..., "arguments": {...}}</tool_call>`. Small models do this now and then. Returns (name,
    arguments JSON) when the whole reply is one such call to a known tool, else None (a normal answer)."""
    m = _WRITTEN_CALL.match(content)
    if m and m.group(1) in by_name:
        try:
            json.loads(m.group(2))
        except json.JSONDecodeError:
            return None
        return m.group(1), m.group(2)
    m = _TAGGED_CALL.match(content)
    if m:
        try:
            call = json.loads(m.group(1))
        except json.JSONDecodeError:
            return None
        if isinstance(call, dict) and call.get("name") in by_name:
            return call["name"], json.dumps(call.get("arguments") or {})
    return None


# ---------- backend: plain OpenAI-style loop ----------
def run_openai(
    cfg: Config,
    system: str,
    tools: list[Callable],
    query: str,
    max_steps: int = DEFAULT_MAX_STEPS,
    model: str | None = None,
) -> llm.Result:
    name = llm.model_for(cfg, "chat", model)
    by_name = {fn.__name__: fn for fn in tools}
    schemas = [tool_schema(fn) for fn in tools]
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": query}]
    steps: list[dict] = []
    tokens = output_tokens = text_calls = 0
    answered, route = name, None  # a Lemonade router may pick a different model for each step; report the last
    t0 = time.perf_counter()

    def result(text: str, **extra) -> llm.Result:
        ms = int((time.perf_counter() - t0) * 1000)
        device, backend = llm.placement(cfg, answered)
        return llm.Result(
            text=text,
            ms=ms,
            model=answered,
            tokens=tokens or None,
            output_tokens=output_tokens or None,
            data={
                "steps": steps,
                "backend": "openai",
                **({"text_tool_calls": text_calls} if text_calls else {}),
                **extra,
            },
            device=device,
            backend=backend,
            route=route,
        )

    for _ in range(max_steps):
        with llm.calling(cfg, name):
            resp = llm.client(cfg).chat.completions.create(
                model=name, messages=messages, tools=schemas, tool_choice="auto"
            )
        answered, route = llm.routed(name, resp)
        tokens += resp.usage.total_tokens if resp.usage else 0
        output_tokens += resp.usage.completion_tokens if resp.usage else 0
        msg = resp.choices[0].message
        calls = [(tc.id, tc.function.name, tc.function.arguments) for tc in msg.tool_calls or []]
        if not calls:
            written = text_tool_call(msg.content or "", by_name)
            if written is None:
                return result(msg.content or "", max_steps_reached=False)
            calls = [(f"text_call_{len(steps) + 1}", *written)]  # the model wrote the call as text; run it anyway
            text_calls += 1
        messages.append(
            {
                "role": "assistant",
                "content": (msg.content or "") if msg.tool_calls else "",  # a written call is shown as the call
                "tool_calls": [
                    {"id": cid, "type": "function", "function": {"name": tool, "arguments": arguments}}
                    for cid, tool, arguments in calls
                ],
            }
        )
        for cid, tool, arguments in calls:  # not `name`: that is the model
            args, out = _call(by_name, tool, arguments)
            steps.append({"tool": tool, "args": args, "result": out})
            messages.append({"role": "tool", "tool_call_id": cid, "content": out})
    return result(
        f"Stopped after {max_steps} steps without a final answer. The steps so far are listed below.",
        max_steps_reached=True,
    )


# ---------- backend: AMD GAIA ----------
def _never_raises(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 - same contract as the plain loop
            return f"error: {e}"

    return wrapper


def gaia_agent_class(Agent: type, gaia_tool: Callable, system: str, tools: list[Callable]) -> type:
    """A GAIA Agent subclass that runs the app's tools with the app's system prompt."""
    wrapped = [_never_raises(fn) for fn in tools]
    own = frozenset(fn.__name__ for fn in tools)

    class KitAgent(Agent):
        def _get_system_prompt(self) -> str:
            return system

        def _register_tools(self) -> None:
            for fn in wrapped:
                gaia_tool(fn)

        @classmethod
        def confirmation_required_tools(cls) -> frozenset:
            # GAIA gates its own dangerous tools by name (write_file, run_shell_command, ...) and denies them when
            # no human can click "allow", which is always the case behind this server. The app's tools only share
            # those names: the app author wrote them and confines them (desk-agent: safe_path). Un-gate exactly
            # those; every GAIA built-in stays gated.
            return super().confirmation_required_tools() - own

    return KitAgent


def run_gaia(
    cfg: Config,
    system: str,
    tools: list[Callable],
    query: str,
    max_steps: int = DEFAULT_MAX_STEPS,
    model: str | None = None,
) -> llm.Result:
    """Run the tools through GAIA's Agent (API read from amd-gaia 0.27: subclass Agent, register @tool functions
    in _register_tools, process_query returns a dict with result/status/tool_calls/total_tokens)."""
    try:
        from gaia.agents.base import Agent
        from gaia.agents.base import tool as gaia_tool
    except ImportError as e:
        raise ValueError(f"GAIA is not installed (pip install amd-gaia): {e}") from e

    name = llm.model_for(cfg, "chat", model)
    KitAgent = gaia_agent_class(Agent, gaia_tool, system, tools)
    t0 = time.perf_counter()
    agent = KitAgent(
        base_url=cfg.lemonade_url,
        model_id=name,
        max_steps=max_steps,
        silent_mode=True,
        skip_lemonade=True,  # Lemonade is already running; don't let GAIA manage or reload models
        host="conversation",  # return the model's answer as written
    )
    res = agent.process_query(query, max_steps=max_steps)
    if res.get("model_server_down") or res.get("model_unreachable"):
        raise llm.LemonadeError(f"Lemonade is not reachable at {cfg.lemonade_url}. Start the Lemonade app, then retry.")
    if res.get("status") != "success" or res.get("model_failed"):
        raise RuntimeError(
            f"GAIA run did not finish (status={res.get('status')}, stop_reason={res.get('stop_reason')})"
        )
    steps = [
        {"tool": c.get("name"), "args": c.get("args") or {}, "result": _as_text(c.get("result"))}
        for c in res.get("tool_calls") or []
    ]
    device, backend = llm.placement(cfg, name)  # GAIA calls Lemonade itself; ask Lemonade where the model ran
    return llm.Result(
        text=str(res.get("result") or ""),
        ms=int((time.perf_counter() - t0) * 1000),
        model=name,
        tokens=res.get("total_tokens"),
        output_tokens=res.get("output_tokens"),
        data={"steps": steps, "backend": "gaia", "max_steps_reached": bool(res.get("max_steps_reached"))},
        device=device,
        backend=backend,
    )


# ---------- dispatch ----------
def run_agent(
    cfg: Config,
    system: str,
    tools: list[Callable],
    query: str,
    max_steps: int = DEFAULT_MAX_STEPS,
    backend: str = "auto",
    model: str | None = None,
) -> llm.Result:
    if backend == "openai":
        return run_openai(cfg, system, tools, query, max_steps, model)
    if backend == "gaia":
        return run_gaia(cfg, system, tools, query, max_steps, model)
    if backend != "auto":
        raise ValueError(f"agent_backend must be auto, gaia or openai, not '{backend}'")
    try:
        return run_gaia(cfg, system, tools, query, max_steps, model)
    except llm.LemonadeError:
        raise  # Lemonade down: the fallback would fail the same way
    except Exception as e:  # noqa: BLE001 - any GAIA problem means: use the plain loop
        reason = f"GAIA unavailable or failed: {e}"
    r = run_openai(cfg, system, tools, query, max_steps, model)
    r.data["fallback_reason"] = reason
    return r


ROUTE_PROMPT = "_route"
MAX_GROUPS = 3


def route_tools(cfg: Config, app: AppSpec, query: str, tools: list[Callable], model: str | None = None):
    """app.yaml `tool_routing: true`: ask the chat model which tool groups (fn.group) the request needs (1-3) and
    keep only those groups' tools; a tool without a group (the toolbox) always stays. Returns (tools, step) where
    step is a record for the result's steps, or None when routing is off or there is nothing to choose from.
    A routing answer that names no known group keeps every tool, so routing can only narrow, never break, a run."""
    if not app.options.get("tool_routing"):
        return tools, None
    groups: dict[str, str] = {}
    for fn in tools:
        g = getattr(fn, "group", None)
        if g and g not in groups:
            groups[g] = getattr(fn, "group_doc", "") or ""
    if len(groups) <= 1:
        return tools, None
    listing = "\n".join(f"- {g}: {doc}" if doc else f"- {g}" for g, doc in groups.items())
    prompt = render(app.dir, ROUTE_PROMPT, input=query, groups=listing)
    schema = {
        "type": "object",
        "properties": {
            "groups": {"type": "array", "items": {"type": "string", "enum": list(groups)}, "maxItems": MAX_GROUPS}
        },
        "required": ["groups"],
        "additionalProperties": False,
    }
    try:
        r = llm.chat_json(cfg, [{"role": "user", "content": prompt}], schema, model=model)
        picked = r.data.get("groups") if isinstance(r.data, dict) else None
    except llm.LemonadeError:
        raise
    except Exception as e:  # noqa: BLE001 - a bad routing answer means: run with every tool
        return tools, {"tool": "route", "args": {"query": query}, "result": f"error: {e} (kept all groups)"}
    chosen = [g for g in dict.fromkeys(picked or []) if g in groups][:MAX_GROUPS]
    if not chosen:
        return tools, {"tool": "route", "args": {"query": query}, "result": "no group picked (kept all groups)"}
    kept = [fn for fn in tools if getattr(fn, "group", None) in (None, *chosen)]
    return kept, {"tool": "route", "args": {"query": query}, "result": f"groups: {', '.join(chosen)}", "groups": chosen}


class ToolRoutingError(llm.LemonadeError):
    """The model failed while selecting tool groups, before any app tool could run."""


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    system = render(app.dir, req.prompt, input=req.input)
    tools = load_tools(app.dir)  # before the snapshot: files a tools module sets up on import aren't this run's work
    try:
        tools, route_step = route_tools(cfg, app, req.input, tools, model=req.model)
    except llm.LemonadeError as error:
        raise ToolRoutingError(str(error), error.status, code=error.code) from error
    gates = any(getattr(fn, "risk", None) in ("act", "blocked") for fn in tools)
    approvals = load_approvals(app.dir) if gates else None
    tools, filed = guard_tools(cfg, app, tools, req.input, approvals)
    before = sandbox.snapshot(app)
    result = run_agent(
        cfg,
        system,
        tools,
        req.input,
        max_steps=int(app.options.get("max_steps", DEFAULT_MAX_STEPS)),
        backend=str(app.options.get("agent_backend", "auto")),
        model=req.model,
    )
    if route_step:
        result.data["steps"] = [route_step, *result.data.get("steps", [])]
        if "groups" in route_step:
            result.data["groups"] = route_step["groups"]
    if filed:
        result.data["approvals"] = filed
    result.data["files"] = sandbox.changed(app, before)
    return result
