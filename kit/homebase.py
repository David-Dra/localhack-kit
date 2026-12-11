"""Homebase page helpers: the tool catalogue from apps/homebase/skills/*.py and the action-card feed."""

from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path

import yaml

log = logging.getLogger(__name__)


def _app_dir(root: Path) -> Path:
    return Path(root) / "apps" / "homebase"


def _describe(tool) -> tuple[str, str] | None:
    """(name, description) from a tool: a dict (OpenAI schema or flat) or a function."""
    if isinstance(tool, dict):
        spec = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        name = spec.get("name")
        return (str(name), str(spec.get("description") or "")) if name else None
    if callable(tool):
        doc = (tool.__doc__ or "").strip().splitlines()
        return tool.__name__, doc[0] if doc else ""
    return None


def tools(root: Path) -> list[dict]:
    """Every tool in every skill module, sorted by group then name. A broken module is skipped, not fatal."""
    skills = _app_dir(root) / "skills"
    out: list[dict] = []
    if not skills.is_dir():
        return out
    for path in sorted(skills.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"homebase_skill_{path.stem}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception as e:  # noqa: BLE001 (a skill module may be half written)
            log.warning("homebase skill %s not loaded: %s", path.name, e)
            continue
        group = str(getattr(mod, "GROUP", path.stem))
        found = getattr(mod, "TOOLS", None) or []
        pairs = found.items() if isinstance(found, dict) else ((None, t) for t in found)
        for key, t in pairs:
            d = _describe(t) or ((str(key), "") if key else None)
            if d:
                out.append({"name": str(key) if key else d[0], "group": group, "description": d[1]})
    return sorted(out, key=lambda t: (t["group"], t["name"]))


def demo(root: Path) -> list[str]:
    """The demo reel's prompts (apps/homebase/demo.yaml `prompts:`), empty if the file is missing or broken."""
    path = _app_dir(root) / "demo.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    return [str(p) for p in (data.get("prompts") or []) if p] if isinstance(data, dict) else []


def feed(root: Path, limit: int = 50) -> list[dict]:
    """The newest `limit` cards from sandbox/feed.jsonl, newest first. Bad lines are skipped."""
    path = _app_dir(root) / "sandbox" / "feed.jsonl"
    if not path.is_file():
        return []
    cards = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            card = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            continue
        if isinstance(card, dict):
            cards.append(card)
    return list(reversed(cards[-limit:]))
