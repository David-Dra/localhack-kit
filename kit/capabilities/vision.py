"""vision: an image (data URL) plus the app's prompt in, structured JSON out.

Small vision models often wrap JSON in ```json fences or add a sentence around it; llm.parse_json strips that. If the
reply still isn't JSON, the raw text comes back with parse_error=True instead of an HTTP 500.
"""

from __future__ import annotations

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render, schema


def with_summary(result: llm.Result, parsed: bool = False) -> llm.Result:
    """Parse the reply as JSON into result.data (unless llm.chat_json already did); show its "summary" (if any) as
    the answer text."""
    if not parsed:
        result.data = llm.parse_json(result.text)
    summary = result.data.get("summary")
    if isinstance(summary, str) and summary.strip():
        result.text = summary.strip()
    return result


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    if not req.image:
        raise ValueError("image required: upload or take a photo first")
    if not req.image.startswith("data:image/"):
        raise ValueError("image must be a data URL of an image (data:image/...)")
    text = render(app.dir, req.prompt, input=req.input)
    messages = [
        {
            "role": "user",
            "content": [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": req.image}}],
        }
    ]
    shape = schema(app.dir, req.prompt)  # prompts/<prompt>.schema.json: the answer is held to it
    return with_summary(llm.chat_json(cfg, messages, shape, role="vision", model=req.model), parsed=True)
