"""Prompt files: apps/<name>/prompts/<prompt>.md with {{placeholders}}.

Read from disk on every call, so editing a prompt shows up on the next request without a restart.
Only double braces are placeholders; single braces (JSON examples like {"total": 0}) pass through unchanged.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def prompt_path(app_dir: Path, name: str) -> Path:
    return Path(app_dir) / "prompts" / f"{name}.md"


def schema(app_dir: Path, name: str) -> dict | None:
    """The JSON schema next to a prompt (prompts/<name>.schema.json), or None. With one, the model's answer is
    held to it while it is generated (Lemonade's response_format json_schema), so it always parses."""
    path = Path(app_dir) / "prompts" / f"{name}.schema.json"
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path.name} is not valid JSON: {e}") from e
    if not isinstance(value, dict) or value.get("type") != "object":
        raise ValueError(f'{path.name} must be a JSON schema for an object ({{"type": "object", ...}})')
    return value


def render(app_dir: Path, name: str, /, **vars) -> str:
    # Positional-only, so a prompt may use {{name}} or {{app_dir}} as placeholders.
    path = prompt_path(app_dir, name)
    if not path.is_file():
        available = sorted(p.stem for p in path.parent.glob("*.md"))
        raise FileNotFoundError(
            f"prompt '{name}' not found in {path.parent} (available: {', '.join(available) or 'none'})"
        )
    text = path.read_text(encoding="utf-8")

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in vars:
            raise KeyError(f"prompt '{name}' needs {{{{{key}}}}} but no value was given for '{key}'")
        return str(vars[key])

    return PLACEHOLDER.sub(sub, text)
