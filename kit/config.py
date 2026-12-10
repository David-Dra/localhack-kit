"""Config loading: config.yaml + a machine profile from profiles/<name>.yaml.

Priority for `profile` and `app`: function argument > env (LOCALHACK_PROFILE / LOCALHACK_APP) > config.yaml.
The profile supplies `lemonade_url` and one model per role. config.yaml may override either one
(`lemonade_url:` or a partial `models:` map), which is handy for a one-off model swap on one machine.
LOCALHACK_LEMONADE_URL overrides lemonade_url everywhere (Docker sets it to reach Lemonade on the host).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ROLES = ("chat", "vision", "embed", "stt", "tts", "image")
DEFAULT_URL = "http://localhost:13305/api/v1"


@dataclass
class Config:
    root: Path
    profile: str
    app: str
    lemonade_url: str
    models: dict[str, str] = field(default_factory=dict)


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def available_profiles(root: Path = ROOT) -> list[str]:
    return sorted(p.stem for p in (root / "profiles").glob("*.yaml"))


def load_config(profile: str | None = None, app: str | None = None, root: Path = ROOT) -> Config:
    root = Path(root)
    base = _read_yaml(root / "config.yaml")

    profile = profile or os.environ.get("LOCALHACK_PROFILE") or base.get("profile") or "mac"
    app = app or os.environ.get("LOCALHACK_APP") or base.get("app") or "study-buddy"

    profile_path = root / "profiles" / f"{profile}.yaml"
    if not profile_path.exists():
        names = ", ".join(available_profiles(root)) or "(none found)"
        raise ValueError(f"unknown profile '{profile}'. Available profiles: {names}")
    prof = _read_yaml(profile_path)

    models = {role: "" for role in ROLES}
    models.update({k: str(v) for k, v in (prof.get("models") or {}).items() if v})
    models.update({k: str(v) for k, v in (base.get("models") or {}).items() if v})

    # The env var wins so a container can point at Lemonade on its host without editing files.
    url = os.environ.get("LOCALHACK_LEMONADE_URL") or base.get("lemonade_url") or prof.get("lemonade_url")
    url = str(url or DEFAULT_URL).rstrip("/")
    return Config(root=root, profile=profile, app=app, lemonade_url=url, models=models)
