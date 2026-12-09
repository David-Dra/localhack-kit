"""vision: an image (data URL) plus the app's prompt in, structured JSON out.

Small vision models often wrap JSON in ```json fences or add a sentence around it. We strip that; if the reply
still isn't JSON, the raw text comes back with parse_error=True instead of an HTTP 500.
"""

from __future__ import annotations

import json
import re

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render

_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


def parse_json(text: str) -> dict:
    """Best-effort JSON from a model reply. Always returns a dict."""
    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            value = json.loads(c.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        return value if isinstance(value, dict) else {"items": value} if isinstance(value, list) else {"value": value}
    return {"raw": text, "parse_error": True}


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
    result = llm.chat(cfg, messages, role="vision", model=req.model)
    result.data = parse_json(result.text)
    summary = result.data.get("summary")
    if isinstance(summary, str) and summary.strip():
        result.text = summary.strip()
    return result
