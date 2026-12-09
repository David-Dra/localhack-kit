"""chat: system prompt from the app's prompt file, the user's input as the message."""

from __future__ import annotations

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    system = render(app.dir, req.prompt, input=req.input)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": req.input}]
    return llm.chat(cfg, messages, role="chat", model=req.model)
