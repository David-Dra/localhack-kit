"""Playground: run the same input through two variants (prompt file and/or model) and log every run.

The log is runs/log.jsonl (git-ignored), one JSON line per pair, so prompt experiments can be compared later.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from kit import capabilities
from kit.apps import AppSpec, RunRequest
from kit.config import Config

_log_lock = threading.Lock()


@dataclass
class Variant:
    prompt: str = "system"
    model: str | None = None


def log_path(cfg: Config) -> Path:
    return cfg.root / "runs" / "log.jsonl"


def _error_text(e: Exception) -> str:
    if isinstance(e, KeyError) and e.args:
        return str(e.args[0])
    return str(e) or type(e).__name__


def run_pair(cfg: Config, app: AppSpec, req: RunRequest, a: Variant, b: Variant, log_path: Path) -> dict:
    """Run A then B (sequentially: a laptop runs one model at a time anyway). A failure stays on its own side."""
    out: dict[str, dict] = {}
    entry: dict = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "app": app.name,
        "input": req.input,
        "image": bool(req.image),
    }
    for side, v in (("a", a), ("b", b)):
        try:
            r = capabilities.run(cfg, app, replace(req, prompt=v.prompt, model=v.model or None))
            out[side] = asdict(r)
            entry[side] = {
                "prompt": v.prompt,
                "model": r.model,
                "text": r.text,
                "ms": r.ms,
                "tokens": r.tokens,
                "tokens_per_s": r.tokens_per_s,
                "device": r.device,
                "backend": r.backend,
                "ttft_s": r.ttft_s,
                "decode_tokens_per_s": r.decode_tokens_per_s,
            }
        except Exception as e:  # noqa: BLE001 - one side's failure must not hide the other side's answer
            out[side] = {"error": _error_text(e)}
            entry[side] = {"prompt": v.prompt, "model": v.model, "error": _error_text(e)}

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with _log_lock, log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return out


def read_log(log_path: Path, limit: int = 50) -> list[dict]:
    """Newest first. Skips lines that aren't valid JSON (e.g. a half-written line after a crash)."""
    if not log_path.exists():
        return []
    entries = []
    for line in reversed(log_path.read_text(encoding="utf-8").splitlines()):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
        if len(entries) >= limit:
            break
    return entries
