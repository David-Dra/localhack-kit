"""App registry: each folder apps/<name>/ with an app.yaml is one app.

app.yaml keys: title, description, entry (capability), ui (input widget), models (optional per-role overrides),
plus anything a capability reads (e.g. agent_backend). Folders starting with "_" (like _template) are skipped.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

ENTRIES = ("chat", "docs", "vision", "voice", "agent", "imagegen", "grounded", "vault", "data")
UIS = ("text", "image", "audio", "docs", "vault", "table")


class NotFound(LookupError):
    """Unknown app or prompt. The server maps it to HTTP 404."""


@dataclass
class AppSpec:
    name: str
    title: str
    description: str
    entry: str
    ui: str
    dir: Path
    prompts: list[str]
    models: dict[str, str] = field(default_factory=dict)
    options: dict = field(default_factory=dict)  # every other app.yaml key, for capabilities

    def public(self) -> dict:
        d = asdict(self)
        d.pop("dir")
        return d


@dataclass
class RunRequest:
    input: str = ""
    prompt: str = "system"
    model: str | None = None
    image: str | None = None  # data URL
    session: str = "default"
    tools: bool = False  # the page's 🛠 switch: run through the tool-calling loop with the toolbox (kit/toolbox.py)


def apps_dir(root: Path) -> Path:
    return Path(root) / "apps"


def _load(app_dir: Path) -> AppSpec:
    data = yaml.safe_load((app_dir / "app.yaml").read_text(encoding="utf-8")) or {}
    entry = data.pop("entry", "chat")
    ui = data.pop("ui", "text")
    if entry not in ENTRIES:
        raise ValueError(f"{app_dir.name}/app.yaml: entry '{entry}' must be one of {', '.join(ENTRIES)}")
    if ui not in UIS:
        raise ValueError(f"{app_dir.name}/app.yaml: ui '{ui}' must be one of {', '.join(UIS)}")
    return AppSpec(
        name=app_dir.name,
        title=str(data.pop("title", app_dir.name)),
        description=str(data.pop("description", "")),
        entry=entry,
        ui=ui,
        dir=app_dir,
        # prompts/_name.md are the capability's own steps (e.g. the vault's _classify): not offered in the picker.
        prompts=sorted(p.stem for p in (app_dir / "prompts").glob("*.md") if not p.stem.startswith("_")),
        models={k: str(v) for k, v in (data.pop("models", None) or {}).items() if v},
        options=data,
    )


def list_apps(root: Path) -> list[AppSpec]:
    base = apps_dir(root)
    if not base.is_dir():
        return []
    return [
        _load(d)
        for d in sorted(base.iterdir())
        if d.is_dir() and not d.name.startswith((".", "_")) and (d / "app.yaml").is_file()
    ]


def load_app(root: Path, name: str) -> AppSpec:
    app_dir = apps_dir(root) / name
    if "/" in name or "\\" in name or not (app_dir / "app.yaml").is_file():
        known = ", ".join(a.name for a in list_apps(root)) or "none"
        raise NotFound(f"app '{name}' not found (apps: {known})")
    return _load(app_dir)
