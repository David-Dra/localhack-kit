"""Capability registry. A capability is a function (cfg, app, req) -> Result; an app picks one with `entry:`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from kit.apps import AppSpec, NotFound, RunRequest
from kit.capabilities import agent, chat, data, docs, grounded, imagegen, vault, vision, voice
from kit.config import Config
from kit.llm import Result

Capability = Callable[[Config, AppSpec, RunRequest], Result]

CAPABILITIES: dict[str, Capability] = {
    "chat": chat.run,
    "docs": docs.run,
    "vision": vision.run,
    "voice": voice.run,  # typed text; audio goes through POST /api/apps/<name>/audio
    "agent": agent.run,
    "imagegen": imagegen.run,
    "grounded": grounded.run,  # answers only from apps/<name>/knowledge/ (CAG or RAG)
    "vault": vault.run,  # finds filed documents; filing goes through POST /api/apps/<name>/vault
    "data": data.run,  # questions about CSV tables (POST /api/apps/<name>/tables), answered with read-only SQL
}


def app_config(cfg: Config, app: AppSpec) -> Config:
    """The profile's models with the app's `models:` overrides on top."""
    return replace(cfg, models={**cfg.models, **app.models})


def run(cfg: Config, app: AppSpec, req: RunRequest) -> Result:
    if req.prompt not in app.prompts:
        raise NotFound(
            f"prompt '{req.prompt}' not found in app '{app.name}' (prompts: {', '.join(app.prompts) or 'none'})"
        )
    if req.tools:
        from kit import toolbox  # imports this package's agent module

        return toolbox.run(app_config(cfg, app), app, req)
    fn = CAPABILITIES.get(app.entry)
    if fn is None:
        raise ValueError(f"capability '{app.entry}' is not available")
    return fn(app_config(cfg, app), app, req)
