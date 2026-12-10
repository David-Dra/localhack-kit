"""The one place that talks to Lemonade (OpenAI-compatible API).

Every model call goes through here so errors come out the same way: a `LemonadeError` with HTTP status 503 and a
message a teammate can act on (start Lemonade, or `lemonade pull <model>`), never a stack trace.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
import openai

from kit.config import Config

# Tests swap this for an httpx.Client with a MockTransport. None means a normal network client.
http_client: httpx.Client | None = None

# First request to a model loads it into memory, which can take a while on a laptop.
TIMEOUT_S = 600.0


@dataclass
class Result:
    text: str
    ms: int
    model: str
    tokens: int | None = None  # prompt + output
    data: dict = field(default_factory=dict)
    output_tokens: int | None = None
    tokens_per_s: float | None = None  # output tokens per second of wall time (includes prompt reading)
    cached_tokens: int | None = None  # prompt tokens Lemonade reused from its KV cache instead of reading again

    def __post_init__(self) -> None:
        if self.tokens_per_s is None:
            self.tokens_per_s = speed(self.output_tokens, self.ms)


def speed(output_tokens: int | None, ms: int) -> float | None:
    """Output tokens per second, rounded to 0.1; None when unknown."""
    if not output_tokens or ms <= 0:
        return None
    return round(output_tokens / (ms / 1000), 1)


class LemonadeError(Exception):
    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def client(cfg: Config) -> openai.OpenAI:
    return openai.OpenAI(
        base_url=cfg.lemonade_url,
        api_key=os.environ.get("LEMONADE_API_KEY") or "lemonade",  # Lemonade ignores it unless configured
        http_client=http_client,
        max_retries=0,
        timeout=TIMEOUT_S,
    )


def model_for(cfg: Config, role: str, model: str | None = None) -> str:
    name = model or cfg.models.get(role, "")
    if not name:
        raise LemonadeError(
            f"No model set for role '{role}'. Add `{role}: <model>` under models in profiles/{cfg.profile}.yaml."
        )
    return name


@contextmanager
def calling(cfg: Config, model: str) -> Iterator[None]:
    """Turn openai exceptions into a readable LemonadeError."""
    try:
        yield
    except openai.APIConnectionError as e:
        raise LemonadeError(
            f"Lemonade is not reachable at {cfg.lemonade_url}. Start the Lemonade app "
            f"(check with `lemonade status`), then retry."
        ) from e
    except openai.APIStatusError as e:
        body = e.body if isinstance(e.body, dict) else {}
        err = body.get("error", body) if isinstance(body, dict) else {}
        code = err.get("code") if isinstance(err, dict) else None
        detail = err.get("message") if isinstance(err, dict) else None
        if e.status_code == 404 or code == "model_not_found":
            raise LemonadeError(f"Model '{model}' is not available in Lemonade. Run: lemonade pull {model}") from e
        raise LemonadeError(f"Lemonade returned HTTP {e.status_code} for model '{model}': {detail or e.message}") from e


_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


def parse_json(text: str) -> dict:
    """Best-effort JSON from a model reply; always returns a dict.

    Small models wrap JSON in ```json fences or add a sentence around it, so we try: fenced blocks, the whole text,
    then the outermost {...}. A list becomes {"items": [...]}. If nothing parses: {"raw": text, "parse_error": True}.
    """
    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            value = json.loads(c.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
        return {"items": value} if isinstance(value, list) else {"value": value}
    return {"raw": text, "parse_error": True}


def downloaded_models(cfg: Config) -> list[str]:
    """IDs Lemonade has on disk (GET /models without show_all)."""
    return [m["id"] for m in downloaded_model_info(cfg)]


def downloaded_model_info(cfg: Config) -> list[dict]:
    """[{"id", "labels"}] for every downloaded model. Lemonade labels models: chat, vision, tool-calling,
    embeddings, image, transcription, tts. labels is None when the server does not send them."""
    with calling(cfg, "(model list)"):
        data = client(cfg).models.list().data
    return [{"id": m.id, "labels": (m.model_extra or {}).get("labels")} for m in data]


def embed(cfg: Config, texts: list[str], role: str = "embed", model: str | None = None) -> list[list[float]]:
    name = model_for(cfg, role, model)
    with calling(cfg, name):
        resp = client(cfg).embeddings.create(model=name, input=texts)
    return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]


def chat(cfg: Config, messages: list[dict], role: str = "chat", model: str | None = None, **kw) -> Result:
    name = model_for(cfg, role, model)
    t0 = time.perf_counter()
    with calling(cfg, name):
        resp = client(cfg).chat.completions.create(model=name, messages=messages, **kw)
    ms = int((time.perf_counter() - t0) * 1000)
    msg = resp.choices[0].message if resp.choices else None
    usage = resp.usage
    details = getattr(usage, "prompt_tokens_details", None) if usage else None
    return Result(
        text=(msg.content or "") if msg else "",
        ms=ms,
        model=name,
        tokens=usage.total_tokens if usage else None,
        output_tokens=usage.completion_tokens if usage else None,
        cached_tokens=getattr(details, "cached_tokens", None),
    )
