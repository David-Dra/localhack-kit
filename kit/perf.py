"""Performance page (web/performance.html): Lemonade's live counters, the same prompt on several chat models, and
which of Lemonade's runtimes this machine can run.

Everything comes from Lemonade on this machine: GET /stats (last request and running totals), GET /system-info
(recipes and backends with their state here) and chat calls through kit/llm.py for the comparison.
"""

from __future__ import annotations

import time

from kit import llm
from kit.config import Config

BENCH_MAX_TOKENS = 160
BENCH_MAX_PROMPT = 2000
# Backends that need AMD hardware, and what they run on.
AMD_BACKENDS = {
    "npu": "Ryzen AI NPU",
    "rocm": "Radeon GPU (ROCm)",
    "hrx": "AMD GPU (HRX, experimental)",
}


def _num(value) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def live(cfg: Config) -> dict:
    """Lemonade's counters: the last request and the totals since Lemonade started."""
    s = llm.lemonade_get(cfg, "stats")
    prompt_total, cache_total = _num(s.get("prompt_tokens_total")), _num(s.get("cache_tokens_total"))
    live_now = s.get("live") if isinstance(s.get("live"), dict) else {}
    return {
        "lemonade": bool(s),
        "last": {
            "tokens_per_s": _num(s.get("tokens_per_second")),
            "ttft_s": _num(s.get("time_to_first_token")),
            "prompt_tokens": _num(s.get("prompt_tokens")),
            "cache_tokens": _num(s.get("cache_tokens")),
            "output_tokens": _num(s.get("output_tokens")),
        },
        "totals": {
            "requests": _num(s.get("request_count_total")),
            "prompt_tokens": prompt_total,
            "cache_tokens": cache_total,
            "output_tokens": _num(s.get("output_tokens_total")),
            # Lemonade's prompt tokens include the ones reused from its KV cache.
            "cache_share": round(cache_total / prompt_total, 3) if prompt_total and cache_total is not None else None,
            "routing_decisions": _num(s.get("routing_decisions_total")),
            "routing_switches": _num(s.get("routing_switches_total")),
        },
        "now": {
            "active_requests": _num(live_now.get("active_requests")),
            "tokens_per_s": _num(live_now.get("estimated_tokens_per_second")),
        },
    }


def runtimes(cfg: Config) -> dict:
    """Every Lemonade recipe/backend with its state on this machine: installed | installable | unsupported."""
    info = llm.lemonade_get(cfg, "system-info")
    rows = []
    for recipe, spec in (info.get("recipes") or {}).items():
        for backend, b in ((spec or {}).get("backends") or {}).items():
            if not isinstance(b, dict):
                continue
            rows.append(
                {
                    "recipe": recipe,
                    "backend": backend,
                    "state": str(b.get("state") or "unknown"),
                    "description": str(b.get("description") or ""),
                    "note": str(b.get("message") or "").strip(),
                    "tier": str(b.get("tier") or ""),
                    "amd": AMD_BACKENDS.get(backend),
                }
            )
    order = {"installed": 0, "installable": 1, "unsupported": 2}
    rows.sort(key=lambda r: (order.get(r["state"], 3), r["recipe"], r["backend"]))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return {"processor": info.get("Processor"), "runtimes": rows, "counts": counts}


def chat_models(cfg: Config) -> list[str]:
    """Downloaded models Lemonade labels `chat` (a router collection included: it answers like one)."""
    return sorted(m["id"] for m in llm.downloaded_model_info(cfg) if m["labels"] is None or "chat" in m["labels"])


def bench(cfg: Config, model: str, prompt: str) -> dict:
    """One model, one prompt, measured warm: a 1-token call loads the model first (timed apart as load_s), then the
    prompt runs with up to BENCH_MAX_TOKENS output tokens at temperature 0."""
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("type a prompt to compare the models with")
    if len(prompt) > BENCH_MAX_PROMPT:
        raise ValueError(f"keep the prompt under {BENCH_MAX_PROMPT} characters")
    if model not in chat_models(cfg):
        raise ValueError(
            f"{model} is not a downloaded chat model. Pull it first (lemonade pull {model}): "
            "the kit never lets Lemonade download a model while it runs."
        )
    t0 = time.perf_counter()
    llm.chat(cfg, [{"role": "user", "content": "Reply with: ok"}], model=model, max_tokens=1)
    load_s = round(time.perf_counter() - t0, 2)
    r = llm.chat(cfg, [{"role": "user", "content": prompt}], model=model, max_tokens=BENCH_MAX_TOKENS, temperature=0)
    return {
        "model": r.model,
        "asked": model,
        "route": r.route,
        "load_s": load_s,
        "ms": r.ms,
        "ttft_s": r.ttft_s,
        "decode_tokens_per_s": r.decode_tokens_per_s,
        "tokens_per_s": r.tokens_per_s,
        "output_tokens": r.output_tokens,
        "cached_tokens": r.cached_tokens,
        "device": r.device,
        "backend": r.backend,
        "text": r.text.strip()[:400],
    }
