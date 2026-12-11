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
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field

import httpx
import openai

from kit.config import Config

# Tests swap this for an httpx.Client with a MockTransport. None means a normal network client.
http_client: httpx.Client | None = None
_direct_client: ContextVar[httpx.Client | None] = ContextVar("lemonade_direct_client", default=None)

# First request to a model loads it into memory, which can take a while on a laptop.
TIMEOUT_S = 600.0


@contextmanager
def direct_transport() -> Iterator[None]:
    """Disable environment proxies and redirects for a caller that has verified its Lemonade endpoint."""
    with httpx.Client(timeout=TIMEOUT_S, trust_env=False, follow_redirects=False) as direct_client:
        token = _direct_client.set(http_client if http_client is not None else direct_client)
        try:
            yield
        finally:
            _direct_client.reset(token)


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
    # Where it ran and how fast, from Lemonade (None when it doesn't say): device NPU | GPU | CPU, backend = recipe.
    device: str | None = None
    backend: str | None = None
    ttft_s: float | None = None  # time to first token
    decode_tokens_per_s: float | None = None  # generation speed alone, without reading the prompt
    # Set when a Lemonade router (kit/router.py) picked the model: {"router", "rule", "model"}; `model` above is then
    # the model that answered, not the router's name.
    route: dict | None = None
    # "enforced" when the answer was held to the prompt's JSON schema (chat_json), "unsupported" when the backend
    # refused it and the plain request ran instead; None without a schema.
    schema: str | None = None
    # Keep the response identity separate from the requested model and from Lemonade's routing trace.
    reported_model: str | None = None

    def __post_init__(self) -> None:
        if self.tokens_per_s is None:
            self.tokens_per_s = speed(self.output_tokens, self.ms)

    def public(self) -> dict:
        """Preserve the kit's response format while using the reported identity for local verification."""
        response = asdict(self)
        del response["reported_model"]
        return response


def speed(output_tokens: int | None, ms: int) -> float | None:
    """Output tokens per second, rounded to 0.1; None when unknown."""
    if not output_tokens or ms <= 0:
        return None
    return round(output_tokens / (ms / 1000), 1)


class LemonadeError(Exception):
    def __init__(self, message: str, status: int = 503, *, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


def client(cfg: Config) -> openai.OpenAI:
    return openai.OpenAI(
        base_url=cfg.lemonade_url,
        api_key=os.environ.get("LEMONADE_API_KEY") or "lemonade",  # Lemonade ignores it unless configured
        http_client=_direct_client.get() or http_client,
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
        code = err.get("code") if isinstance(err, dict) and isinstance(err.get("code"), str) else None
        detail = err.get("message") if isinstance(err, dict) else None
        if e.status_code == 404 or code == "model_not_found":
            raise LemonadeError(
                f"Model '{model}' is not available in Lemonade. Run: lemonade pull {model}", code=code
            ) from e
        raise LemonadeError(
            f"Lemonade returned HTTP {e.status_code} for model '{model}': {detail or e.message}", code=code
        ) from e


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
    return [
        {"id": m.id, "labels": (m.model_extra or {}).get("labels"), "size_gb": (m.model_extra or {}).get("size")}
        for m in data
    ]


def embed(cfg: Config, texts: list[str], role: str = "embed", model: str | None = None) -> list[list[float]]:
    name = model_for(cfg, role, model)
    with calling(cfg, name):
        resp = client(cfg).embeddings.create(model=name, input=texts)
    return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]


def thinking_allowed(cfg: Config | None = None) -> bool:
    """LOCALHACK_THINKING (1/0) when set, else the settings page's switch (cfg.thinking), else off."""
    env = os.environ.get("LOCALHACK_THINKING", "").strip().lower()
    if env:
        return env in ("1", "true", "yes", "on")
    return bool(cfg and cfg.thinking)


def chat(cfg: Config, messages: list[dict], role: str = "chat", model: str | None = None, **kw) -> Result:
    name = model_for(cfg, role, model)
    if not thinking_allowed(cfg):
        # Thinking models (MedGemma 2, Gemma 4, Qwen3 hybrids) otherwise spend most of an answer's time on hidden
        # reasoning: MedGemma 2 E4B took 30 s for a 4-line answer with it, 2.5 s without. Non-thinking chat
        # templates ignore the flag. LOCALHACK_THINKING=1 or the settings page lets models think.
        extra = dict(kw.pop("extra_body", None) or {})
        extra["chat_template_kwargs"] = {"enable_thinking": False, **extra.get("chat_template_kwargs", {})}
        kw["extra_body"] = extra
    t0 = time.perf_counter()
    with calling(cfg, name):
        resp = client(cfg).chat.completions.create(model=name, messages=messages, **kw)
    ms = int((time.perf_counter() - t0) * 1000)
    msg = resp.choices[0].message if resp.choices else None
    usage = resp.usage
    details = getattr(usage, "prompt_tokens_details", None) if usage else None
    answered, route = routed(name, resp)
    calls = [
        {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}
        for tc in (getattr(msg, "tool_calls", None) or [])
    ]
    return Result(
        text=(msg.content or "") if msg else "",
        ms=ms,
        model=answered,
        tokens=usage.total_tokens if usage else None,
        output_tokens=usage.completion_tokens if usage else None,
        cached_tokens=getattr(details, "cached_tokens", None),
        route=route,
        reported_model=resp.model,
        data={"tool_calls": calls} if calls else {},  # only when `tools=` was passed and the model called one
        **performance(cfg, answered),
    )


def chat_json(
    cfg: Config, messages: list[dict], schema: dict | None, role: str = "chat", model: str | None = None, **kw
) -> Result:
    """chat() whose answer is parsed into result.data. With a schema, Lemonade holds the model to it while it
    generates (response_format json_schema, strict), so the JSON always parses and has the required fields.
    A backend that refuses response_format (400) gets the plain request; result.schema says which one ran."""
    if schema:
        fmt = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        try:
            result = chat(cfg, messages, role=role, model=model, response_format=fmt, **kw)
            result.data, result.schema = parse_json(result.text), "enforced"
            return result
        except LemonadeError as e:
            if not isinstance(e.__cause__, openai.BadRequestError):
                raise
    result = chat(cfg, messages, role=role, model=model, **kw)
    result.data = parse_json(result.text)
    result.schema = "unsupported" if schema else None
    return result


def routed(name: str, resp) -> tuple[str, dict | None]:
    """(model that answered, route) for a chat completion. A Lemonade router (collection.router) adds
    `x_lemonade_route` {route_to, matched_rule, default_used} to its reply; any other model answers as itself."""
    decision = (getattr(resp, "model_extra", None) or {}).get("x_lemonade_route")
    if not isinstance(decision, dict) or not decision.get("route_to"):
        return name, None
    rule = "default" if decision.get("default_used") or not decision.get("matched_rule") else decision["matched_rule"]
    return str(decision["route_to"]), {"router": name, "rule": rule, "model": str(decision["route_to"])}


# ---------- hardware: Lemonade's own endpoints, outside the OpenAI API ----------
DEVICE_LABELS = {"amd_npu": "NPU", "amd_gpu": "GPU", "nvidia_gpu": "GPU", "metal": "GPU", "cpu": "CPU"}
PLACEMENT_TTL_S = 20.0
_placement: dict[str, tuple[float, str | None, str | None]] = {}


def lemonade_get(cfg: Config, path: str) -> dict:
    """GET {lemonade_url}/{path} (health, stats, system-info) as a dict; {} when Lemonade doesn't answer. Best effort:
    these only describe the hardware, so they must never break an answer."""
    url = f"{cfg.lemonade_url.rstrip('/')}/{path}"
    headers = (
        {"Authorization": f"Bearer {os.environ['LEMONADE_API_KEY']}"} if os.environ.get("LEMONADE_API_KEY") else {}
    )
    try:
        active_client = _direct_client.get() or http_client
        if active_client is not None:
            r = active_client.get(url, headers=headers, timeout=5.0)
        else:
            with httpx.Client(timeout=5.0) as c:
                r = c.get(url, headers=headers)
        r.raise_for_status()
        body = r.json()
    except (httpx.HTTPError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def rerank(cfg: Config, query: str, documents: list[str], model: str | None = None) -> list[float]:
    """Relevance of each document to the query (higher = better, any scale), in the documents' order, from
    Lemonade's /reranking endpoint (llama.cpp rerank models such as bge-reranker-v2-m3)."""
    name = model_for(cfg, "rerank", model)
    data = lemonade_post(cfg, "reranking", {"model": name, "query": query, "documents": documents})
    scores = [float("-inf")] * len(documents)
    for r in data.get("results") or []:
        i = r.get("index")
        if isinstance(i, int) and 0 <= i < len(documents):
            scores[i] = float(r.get("relevance_score", float("-inf")))
    return scores


def lemonade_post(cfg: Config, path: str, body: dict, timeout: float = 120.0) -> dict:
    """POST JSON to {lemonade_url}/{path} (Lemonade's own endpoints: models/register, routing/validate). Unlike
    lemonade_get this is an action the caller asked for, so failures raise a readable LemonadeError."""
    url = f"{cfg.lemonade_url.rstrip('/')}/{path}"
    headers = (
        {"Authorization": f"Bearer {os.environ['LEMONADE_API_KEY']}"} if os.environ.get("LEMONADE_API_KEY") else {}
    )
    try:
        if http_client is not None:
            r = http_client.post(url, json=body, headers=headers, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout) as c:
                r = c.post(url, json=body, headers=headers)
    except httpx.HTTPError as e:
        raise LemonadeError(
            f"Lemonade is not reachable at {cfg.lemonade_url}. Start the Lemonade app, then retry."
        ) from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        err = data.get("error", data) if isinstance(data, dict) else {}
        detail = err.get("message") if isinstance(err, dict) else str(err)
        raise LemonadeError(f"Lemonade refused {path} (HTTP {r.status_code}): {detail or r.text[:300]}", status=400)
    return data if isinstance(data, dict) else {}


def _auth() -> dict:
    key = os.environ.get("LEMONADE_API_KEY")
    return {"Authorization": f"Bearer {key}"} if key else {}


def unload(cfg: Config, model: str) -> None:
    """Ask Lemonade to free a loaded model's memory (it loads again on its next call). Best effort."""
    url = f"{cfg.lemonade_url.rstrip('/')}/unload"
    try:
        if http_client is not None:
            http_client.post(url, json={"model_name": model}, headers=_auth(), timeout=30.0)
        else:
            with httpx.Client(timeout=30.0) as c:
                c.post(url, json={"model_name": model}, headers=_auth())
    except httpx.HTTPError:
        pass


# Loaded model types an image edit pushes out first: on a 16 GB laptop a chat LLM next to the edit model makes the
# system swap (a 50 s edit took 224 s). They load again on their next call, in a few seconds.
EDIT_EVICTS = ("llm", "vlm", "chat")


def edit_image(cfg: Config, png: bytes, prompt: str, size: str, model: str | None = None) -> tuple[str, int, str]:
    """(edited picture as base64 PNG, ms, model) from Lemonade's /images/edits: the picture changed as `prompt` says."""
    name = model_for(cfg, "edit", model)
    try:
        for m in loaded_models(cfg):
            if m["model"] != name and str(m.get("type") or "").lower() in EDIT_EVICTS:
                unload(cfg, m["model"])
    except LemonadeError:
        pass  # can't see what's loaded: edit anyway
    fields = {"model": name, "prompt": prompt, "size": size, "response_format": "b64_json"}
    fields.update({k: str(v) for k, v in cfg.options_for(name).items()})
    files = {"image": ("picture.png", png, "image/png")}
    url = f"{cfg.lemonade_url.rstrip('/')}/images/edits"
    t0 = time.perf_counter()
    try:
        if http_client is not None:
            r = http_client.post(url, data=fields, files=files, headers=_auth(), timeout=TIMEOUT_S)
        else:
            with httpx.Client(timeout=TIMEOUT_S) as c:
                r = c.post(url, data=fields, files=files, headers=_auth())
    except httpx.HTTPError as e:
        raise LemonadeError(
            f"Lemonade is not reachable at {cfg.lemonade_url}. Start the Lemonade app (check with `lemonade status`), "
            f"then retry."
        ) from e
    finally:
        # Lemonade keeps the edit model (5.5 GB) loaded until another image model replaces it, so every later chat
        # answer would share 16 GB with it. Loading it again takes under a second.
        unload(cfg, name)
    ms = int((time.perf_counter() - t0) * 1000)
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        err = data.get("error", data) if isinstance(data, dict) else {}
        detail = err.get("message") if isinstance(err, dict) else str(err)
        if r.status_code == 404:
            raise LemonadeError(f"Model '{name}' is not available in Lemonade. Run the setup script to pull it.")
        raise LemonadeError(f"Lemonade returned HTTP {r.status_code} for model '{name}': {detail or r.text[:300]}")
    items = data.get("data") if isinstance(data, dict) else None
    b64 = items[0].get("b64_json") if items and isinstance(items[0], dict) else None
    if not b64:
        raise LemonadeError(f"Lemonade returned no picture for model '{name}'. Check `lemonade status` and retry.")
    return b64, ms, name


def loaded_models(cfg: Config) -> list[dict]:
    """[{model, device, backend, type}] for every model Lemonade has in memory. device: NPU | GPU | CPU."""
    return [
        {
            "model": m.get("model_name"),
            "device": str(m.get("device") or "").upper() or None,
            "backend": m.get("recipe"),
            "type": m.get("type"),
        }
        for m in lemonade_get(cfg, "health").get("all_models_loaded") or []
        if isinstance(m, dict)
    ]


def resident_tool_models(cfg: Config) -> list[tuple[str, str]]:
    """Local, downloaded model IDs that can call tools and are currently resident on a known device."""
    loaded = {
        row["model"]: row
        for row in loaded_models(cfg)
        if row["type"] == "llm" and row["device"] in {"CPU", "GPU", "NPU"}
    }
    if not loaded:
        return []
    targets = []
    for model in lemonade_get(cfg, "models").get("data") or []:
        if not isinstance(model, dict) or not isinstance(model.get("id"), str):
            continue
        name = model["id"]
        row = loaded.get(name) or loaded.get(name.removeprefix("user."))
        labels, recipe = model.get("labels"), model.get("recipe")
        if (
            row
            and recipe
            and recipe == row["backend"]
            and recipe != "cloud"
            and model.get("downloaded") is True
            and isinstance(labels, list)
            and "chat" in labels
            and "tool-calling" in labels
        ):
            targets.append((name, row["device"]))
    return sorted(targets)


def placement(cfg: Config, model: str, *, fresh: bool = False) -> tuple[str | None, str | None]:
    """(device, backend) Lemonade runs `model` on, cached for a few seconds (a model stays where it was loaded)."""
    hit = _placement.get(model)
    if not fresh and hit and time.monotonic() - hit[0] < PLACEMENT_TTL_S:
        return hit[1], hit[2]
    # Lemonade lists a custom "user.X" model as "X".
    names = {model, model.removeprefix("user.")}
    found = next((m for m in loaded_models(cfg) if m["model"] in names), None)
    device, backend = (found["device"], found["backend"]) if found else (None, None)
    if found:
        _placement[model] = (time.monotonic(), device, backend)
    return device, backend


def performance(cfg: Config, model: str) -> dict:
    """Device, backend, time to first token and decode speed of the request that just finished. Lemonade's /stats
    describe its last request, so two apps answering at the same moment can swap numbers."""
    direct = _direct_client.get() is not None
    device, backend = placement(cfg, model, fresh=direct)
    stats = {} if direct else lemonade_get(cfg, "stats")
    ttft, tps = stats.get("time_to_first_token"), stats.get("tokens_per_second")
    return {
        "device": device,
        "backend": backend,
        "ttft_s": round(float(ttft), 3) if isinstance(ttft, int | float) and ttft > 0 else None,
        "decode_tokens_per_s": round(float(tps), 1) if isinstance(tps, int | float) and tps > 0 else None,
    }


def hardware(cfg: Config) -> dict:
    """This machine as Lemonade sees it: processor, accelerators (NPU / GPU / CPU, available or why not) and the
    models in memory with the device each one runs on."""
    info = lemonade_get(cfg, "system-info")
    devices = []
    for kind, value in (info.get("devices") or {}).items():
        for d in value if isinstance(value, list) else [value]:
            if not isinstance(d, dict) or (not d.get("available") and kind not in ("amd_npu", "amd_gpu")):
                continue  # keep AMD's even when absent, so the panel says why there is no NPU
            devices.append(
                {
                    "kind": kind,
                    "label": DEVICE_LABELS.get(kind, kind.upper()),
                    "name": d.get("name") or "",
                    "available": bool(d.get("available")),
                    "note": "" if d.get("available") else str(d.get("error") or "not found").strip(" |"),
                    "utilization": d.get("utilization") if kind == "amd_npu" else None,
                    "vram_gb": round(d["vram_gb"], 1) if isinstance(d.get("vram_gb"), int | float) else None,
                }
            )
    return {
        "lemonade": bool(info),
        "processor": info.get("Processor"),
        "memory": info.get("Physical Memory"),
        "os": info.get("OS Version"),
        "devices": devices,
        "loaded": loaded_models(cfg),
    }
