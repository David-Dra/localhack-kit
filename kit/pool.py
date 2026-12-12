"""Wind's agent pool: many agents work in the background; the ones that need David hold a tile on a screen.

Each agent runs its task in turns (one agent-loop run each, apps/wind with kit/capabilities/agent.py) in a thread; at
most `max_running` turns run at once and the rest wait as "queued". A turn that files an approval (an "act" tool,
apps/wind/approvals.py) leaves the agent "waiting"; David's decision resumes it:
    confirm -> the action runs once (a draft_email gives a mailto hand-off; nothing is sent), the agent continues;
    edit    -> the action is rejected, the agent waits for the correction ("needs_input"), or continues at once
               with the text that came with the decision;
    abort   -> the action is rejected and the agent stops.
States: queued | working | waiting | needs_input | done | failed | aborted. A waiting (or needs_input) agent holds
the lowest free tile on its screen, else it waits in the review queue (tile None) until one frees up.
Routes: /api/pool/* (router()), this computer only. wind.yaml sets tiles per screen and max_running.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Literal

import yaml
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from kit.access import LOOPBACK
from kit.apps import load_app
from kit.capabilities import agent
from kit.config import Config
from kit.prompts import render

APPROVALS_LOCK = threading.Lock()  # apps/wind/approvals.py is imported fresh per load; its lock lives here

# Okabe-Ito colours, told apart with colour blindness: (hex, English, German), lowest free at spawn.
PALETTE = (
    ("#E69F00", "orange", "orange"),
    ("#56B4E9", "sky blue", "hellblau"),
    ("#009E73", "green", "grün"),
    ("#F0E442", "yellow", "gelb"),
    ("#0072B2", "blue", "blau"),
    ("#D55E00", "red", "rot"),
    ("#CC79A7", "pink", "rosa"),
    ("#FFFFFF", "white", "weiß"),
)
HOLD = ("waiting", "needs_input")  # these hold a tile
END = ("done", "failed", "aborted")
APP = "wind"


def tile_for(screen: int, occupied: set[int], tiles: dict[int, int]) -> int | None:
    """The lowest free tile on that screen, or None (the review queue)."""
    return next((i for i in range(tiles.get(screen, 0)) if i not in occupied), None)


@dataclass
class _Agent:
    id: str
    task: str
    color: str
    names: tuple[str, str]
    screen: int
    state: str = "queued"
    tile: int | None = None
    since: float = field(default_factory=time.monotonic)  # entered the current state
    notes: list[str] = field(default_factory=list)  # what happened since the task began, for the next turn
    open: dict[str, dict] = field(default_factory=dict)  # approval id -> {id, tool, summary}
    unread: bool = False  # an instruction came while a turn was running
    answer: str = ""
    error: str = ""

    def public(self) -> dict:
        return {
            "id": self.id,
            "task": self.task,
            "color": self.color,
            "names": list(self.names),
            "screen": self.screen,
            "state": self.state,
            "tile": self.tile,
            "pending": list(self.open.values()),
            "answer": self.answer,
            "error": self.error,
        }


class Pool:
    def __init__(self, cfg: Config, max_running: int, tiles: dict[int, int]):
        self.cfg, self.max_running = cfg, max(1, int(max_running))
        self.tiles = {int(k): int(v) for k, v in tiles.items()}
        self.focused: str | None = None
        self._agents: dict[str, _Agent] = {}
        self._running: set[str] = set()
        self._sent: dict[str, dict] = {}
        self._subs: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []
        self._lock = threading.RLock()
        self._ids = itertools.count(1)
        self._approvals_module = None

    # ---------- reading ----------
    def get(self, agent_id: str) -> dict:
        with self._lock:
            return self._agent(agent_id).public()

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [a.public() for a in self._agents.values()]

    def frame(self, agent_id: str) -> bytes | None:
        """The agent's live view (JPEG). None until live views exist (plan Task 5)."""
        self.get(agent_id)
        return None

    async def events(self):
        """Every agent's state now, then each change: {"type": "state", **agent} and {"type": "focus", "id"}."""
        queue: asyncio.Queue = asyncio.Queue()
        sub = (asyncio.get_running_loop(), queue)
        with self._lock:
            now = [a.public() for a in self._agents.values()]
            self._subs.append(sub)
        try:
            for a in now:
                yield {"type": "state", **a}
            while True:
                yield await queue.get()
        finally:
            with self._lock:
                self._subs.remove(sub)

    # ---------- David's side ----------
    def spawn(self, task: str, screen: int) -> dict:
        task = str(task or "").strip()
        if not task:
            raise ValueError("an agent needs a task")
        with self._lock:
            color, en, de = self._colour(int(screen))
            a = _Agent(id=f"a{next(self._ids)}", task=task, color=color, names=(en, de), screen=int(screen))
            self._agents[a.id] = a
            self._changed()
            return a.public()

    def message(self, agent_id: str, text: str, kind: Literal["instruction", "context"]) -> None:
        """A human message. An instruction changes the task and resumes an agent that waits for one; context is
        information only and starts nothing."""
        with self._lock:
            a = self._agent(agent_id)
            if a.state == "aborted":
                raise ValueError(f"agent {agent_id} was stopped")
            if kind == "context":
                a.notes.append(f"- Message from David (context, not an instruction): {text}")
            else:
                self._instruct(a, text)
            self._changed()

    def decide(
        self,
        agent_id: str,
        approval_id: str,
        choice: Literal["confirm", "edit", "abort"],
        text: str = "",
        source: Literal["key", "voice", "countdown"] = "key",
    ) -> dict:
        with self._lock:
            a = self._agent(agent_id)
            shown = a.open.get(approval_id)
        if shown is None:
            return {"status": "error", "error": "already decided"}
        try:
            item = self._approvals().decide(approval_id, choice == "confirm", cfg=self.cfg, source=source)
        except (KeyError, ValueError):  # decided meanwhile (a second key press, the countdown) or gone
            return {"status": "error", "error": "already decided"}
        with self._lock:
            a.open.pop(approval_id, None)
            if choice == "confirm":
                result = str(item.get("result"))[:300]
                a.notes.append(f"- Done, David confirmed it: {shown['summary']}. Result: {result}")
                if not a.open and a.state == "waiting":
                    self._set(a, "queued")
                out = {"status": "done" if item["status"] == "done" else "error"}
                if item.get("handoff"):
                    out["handoff"] = item["handoff"]
                if item["status"] != "done":
                    out["error"] = str(item.get("result"))
            elif choice == "edit":
                a.notes.append(f"- David rejected: {shown['summary']}. Wait for his correction.")
                if a.state == "waiting":
                    self._set(a, "needs_input")
                if text:
                    self._instruct(a, text)
                out = {"status": "rejected"}
            else:
                a.notes.append(f"- David aborted: {shown['summary']}.")
                out = {"status": "rejected"}
            self._changed()
        if choice == "abort":
            self.stop(agent_id)
        return out

    def stop(self, agent_id: str) -> None:
        """Stop the agent and reject what it still waits for. A turn already running ends, but its result is
        dropped (and any approval it filed is rejected)."""
        with self._lock:
            a = self._agent(agent_id)
            if a.state not in END:
                self._set(a, "aborted")
            left, a.open = list(a.open), {}
            self._changed()
        self._deny(left)

    def focus(self, agent_id: str | None) -> None:
        with self._lock:
            if agent_id is not None:
                self._agent(agent_id)
            self.focused = agent_id
            self._emit({"type": "focus", "id": agent_id})

    # ---------- inside (hold self._lock) ----------
    def _agent(self, agent_id: str) -> _Agent:
        try:
            return self._agents[agent_id]
        except KeyError:
            raise KeyError(f"no agent '{agent_id}'") from None

    def _approvals(self):
        if self._approvals_module is None:
            self._approvals_module = agent.load_approvals(load_app(self.cfg.root, APP).dir)
        return self._approvals_module

    def _colour(self, screen: int) -> tuple[str, str, str]:
        live = [a for a in self._agents.values() if a.state not in END]
        used, here = {a.color for a in live}, {a.color for a in live if a.screen == screen}
        for taken in (used, here):  # with more than 8 agents a colour is reused on another screen
            for p in PALETTE:
                if p[0] not in taken:
                    return p
        return PALETTE[len(live) % len(PALETTE)]

    def _instruct(self, a: _Agent, text: str) -> None:
        a.notes.append(f"- Instruction from David: {text}")
        if a.state in ("needs_input", "done", "failed"):
            self._set(a, "queued")
        elif a.state == "working":
            a.unread = True

    def _set(self, a: _Agent, state: str) -> None:
        if a.state != state:
            a.state, a.since = state, time.monotonic()

    def _changed(self) -> None:
        """After any change: start queued turns, give out tiles, tell the listeners what changed."""
        while len(self._running) < self.max_running:
            queued = [a for a in self._agents.values() if a.state == "queued" and a.id not in self._running]
            if not queued:
                break
            a = min(queued, key=lambda x: x.since)
            self._set(a, "working")
            a.unread = False
            self._running.add(a.id)
            threading.Thread(target=self._turn, args=(a,), name=f"wind-{a.id}", daemon=True).start()
        holders = sorted((a for a in self._agents.values() if a.state in HOLD), key=lambda x: x.since)
        for a in self._agents.values():
            if a.state not in HOLD:
                a.tile = None
        for a in holders:
            if a.tile is None:
                occupied = {b.tile for b in holders if b.screen == a.screen and b.tile is not None}
                a.tile = tile_for(a.screen, occupied, self.tiles)
        for a in self._agents.values():
            now = a.public()
            if self._sent.get(a.id) != now:
                self._sent[a.id] = now
                self._emit({"type": "state", **now})

    def _emit(self, event: dict) -> None:
        for loop, queue in list(self._subs):
            try:
                loop.call_soon_threadsafe(queue.put_nowait, event)
            except RuntimeError:  # that listener's loop is closed
                self._subs.remove((loop, queue))

    def _deny(self, approval_ids: list[str]) -> None:
        for approval_id in approval_ids:
            try:
                self._approvals().decide(approval_id, False, cfg=self.cfg, source="key")
            except (KeyError, ValueError):
                pass

    # ---------- a turn (its own thread) ----------
    def _turn(self, a: _Agent) -> None:
        filed: list[dict] = []
        try:
            app = load_app(self.cfg.root, APP)
            tools, filed = agent.guard_tools(self.cfg, app, agent.load_tools(app.dir), a.task, self._approvals())
            with self._lock:
                messages = "\n".join(a.notes) or "- nothing yet"
            result = agent.run_agent(
                self.cfg,
                render(app.dir, "system", input=a.task),
                tools,
                render(app.dir, "_turn", input=a.task, messages=messages),
                max_steps=int(app.options.get("max_steps", agent.DEFAULT_MAX_STEPS)),
                backend=str(app.options.get("agent_backend", "auto")),
            )
            error = ""
        except Exception as e:  # noqa: BLE001 - shown on the agent; the thread must not die silently
            result, error = None, f"{type(e).__name__}: {e}"[:500]
        late: list[str] = []
        with self._lock:
            self._running.discard(a.id)
            if a.state != "working":  # stopped meanwhile: drop the result
                late = [i["id"] for i in filed]
            else:
                a.open.update({i["id"]: {"id": i["id"], "tool": i["tool"], "summary": i["summary"]} for i in filed})
                if error:
                    a.error = error
                    self._set(a, "failed")
                else:
                    a.answer = result.text
                    a.notes.append(f"- Your report after that turn: {result.text}")
                    self._set(a, "waiting" if a.open else "queued" if a.unread else "done")
            self._changed()
        self._deny(late)


# ---------- routes ----------
class SpawnBody(BaseModel):
    task: str
    screen: int = 0


class MessageBody(BaseModel):
    text: str
    kind: Literal["instruction", "context"] = "instruction"


class DecisionBody(BaseModel):
    approval_id: str
    choice: Literal["confirm", "edit", "abort"]
    text: str = ""
    source: Literal["key", "voice", "countdown"] = "key"


class FocusBody(BaseModel):
    agent_id: str | None = None


def _local(request: Request) -> None:
    """Agents act on David's behalf: only this computer (the overlay, a local page) may drive them."""
    if not request.client or request.client.host not in LOOPBACK or request.url.hostname not in LOOPBACK:
        raise HTTPException(403, "Wind's agents answer this computer only (localhost).")
    if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
        raise HTTPException(403, "Open Wind on this computer.")


def settings(cfg: Config) -> dict:
    """wind.yaml at the repo root: tiles per screen and max_running (from the model measurements)."""
    path = cfg.root / "wind.yaml"
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None) or {}
    return {"tiles": data.get("tiles") or {0: 4, 1: 2}, "max_running": data.get("max_running", 4)}


def router(cfg: Config) -> APIRouter:
    api = APIRouter(prefix="/api/pool", tags=["pool"])
    s = settings(cfg)
    pool = Pool(cfg, s["max_running"], s["tiles"])

    def found(fn, *args):
        try:
            return fn(*args)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'\"")) from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @api.post("/agents")
    def spawn(body: SpawnBody, request: Request):
        _local(request)
        return found(pool.spawn, body.task, body.screen)

    @api.get("/agents")
    def agents(request: Request):
        _local(request)
        return {"agents": pool.snapshot(), "focus": pool.focused}

    @api.get("/agents/{agent_id}")
    def one(agent_id: str, request: Request):
        _local(request)
        return found(pool.get, agent_id)

    @api.delete("/agents/{agent_id}")
    def stop(agent_id: str, request: Request):
        _local(request)
        found(pool.stop, agent_id)
        return pool.get(agent_id)

    @api.post("/agents/{agent_id}/messages")
    def message(agent_id: str, body: MessageBody, request: Request):
        _local(request)
        found(pool.message, agent_id, body.text, body.kind)
        return pool.get(agent_id)

    @api.post("/agents/{agent_id}/decisions")
    def decide(agent_id: str, body: DecisionBody, request: Request):
        _local(request)
        return found(pool.decide, agent_id, body.approval_id, body.choice, body.text, body.source)

    @api.get("/agents/{agent_id}/frame.jpg")
    def frame(agent_id: str, request: Request):
        _local(request)
        jpeg = found(pool.frame, agent_id)
        if jpeg is None:
            raise HTTPException(404, "no live view for this agent yet")
        return StreamingResponse(iter([jpeg]), media_type="image/jpeg")

    @api.post("/focus")
    def focus(body: FocusBody, request: Request):
        _local(request)
        found(pool.focus, body.agent_id)
        return {"focus": pool.focused}

    @api.get("/events")
    async def events(request: Request):
        _local(request)

        async def stream():
            async for event in pool.events():
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    return api
