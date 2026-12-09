"""vision: an image (data URL) plus the app's prompt in, structured JSON out.

Small vision models often wrap JSON in ```json fences or add a sentence around it; llm.parse_json strips that. If the
reply still isn't JSON, the raw text comes back with parse_error=True instead of an HTTP 500.
"""

from __future__ import annotations

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render


def with_summary(result: llm.Result) -> llm.Result:
    """Parse the reply as JSON into result.data; show its "summary" (if any) as the answer text."""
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
    return with_summary(llm.chat(cfg, messages, role="vision", model=req.model))
