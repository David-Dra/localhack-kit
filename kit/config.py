"""Config loading: config.yaml + a machine profile from profiles/<name>.yaml + the settings page's runs/settings.json.

Priority for `profile` and `app`: function argument > env (LOCALHACK_PROFILE / LOCALHACK_APP) > runs/settings.json
> config.yaml. The profile supplies `lemonade_url` and one model per role. config.yaml may override either one
(`lemonade_url:` or a partial `models:` map), which is handy for a one-off model swap on one machine; models picked on
the settings page go on top of that. LOCALHACK_LEMONADE_URL overrides lemonade_url everywhere (Docker sets it to reach
Lemonade on the host). LOCALHACK_THINKING beats the page's thinking switch.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ROLES = ("chat", "vision", "embed", "rerank", "stt", "tts", "image", "edit")
DEFAULT_URL = "http://localhost:13305/api/v1"
SETTINGS_FILE = Path("runs") / "settings.json"  # written by the settings page (kit/settings.py), git-ignored
TRUE = ("1", "true", "yes", "on")


@dataclass
class Config:
    root: Path
    profile: str
    app: str
    lemonade_url: str
    models: dict[str, str] = field(default_factory=dict)
    thinking: bool = False  # let thinking models reason before answering (slow); LOCALHACK_THINKING=1 forces it
    voice: str = ""  # kokoro voice for apps without their own `voice:`; "" = kit/capabilities/voice.DEFAULT_VOICE
    pinned: dict[str, str] = field(default_factory=dict)  # setting -> what fixed it for this run (a flag or env)
    # The profile's `custom:` models (user.* entries setup registers): name -> {recipe, checkpoints, options}.
    custom: dict[str, dict] = field(default_factory=dict)

    def options_for(self, model: str) -> dict:
        """Request fields a custom model needs on every call (e.g. steps and cfg_scale for an image model)."""
        opts = (self.custom.get(model) or {}).get("options") or {}
        return dict(opts) if isinstance(opts, dict) else {}


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def available_profiles(root: Path = ROOT) -> list[str]:
    return sorted(p.stem for p in (root / "profiles").glob("*.yaml"))


def read_settings(root: Path) -> dict:
    """runs/settings.json, or {} when it is missing or unreadable (a broken file must not stop the kit)."""
    try:
        data = json.loads((Path(root) / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def default_models(root: Path, profile: str) -> dict[str, str]:
    """The model per role from the profile with config.yaml's `models:` on top: what "default" means on the page."""
    profile_path = Path(root) / "profiles" / f"{profile}.yaml"
    if not profile_path.exists():
        names = ", ".join(available_profiles(root)) or "(none found)"
        raise ValueError(f"unknown profile '{profile}'. Available profiles: {names}")
    models = {role: "" for role in ROLES}
    models.update({k: str(v) for k, v in (_read_yaml(profile_path).get("models") or {}).items() if v})
    models.update({k: str(v) for k, v in (_read_yaml(Path(root) / "config.yaml").get("models") or {}).items() if v})
    return models


def bench_models(root: Path, profile: str) -> list[str]:
    """The profile's `bench:` list: extra chat models for the benchmark page (pulled by setup's --bench). The page
    ticks these first; every other downloaded chat model (e.g. `big:` ones) is listed unticked."""
    names = _read_yaml(Path(root) / "profiles" / f"{profile}.yaml").get("bench") or []
    if not isinstance(names, list):
        raise ValueError(f"profiles/{profile}.yaml: bench must be a list of model names")
    return list(dict.fromkeys(str(n) for n in names if n))


def load_config(profile: str | None = None, app: str | None = None, root: Path = ROOT) -> Config:
    root = Path(root)
    base = _read_yaml(root / "config.yaml")
    saved = read_settings(root)

    pinned = {}
    if profile or os.environ.get("LOCALHACK_PROFILE"):
        pinned["profile"] = "--profile" if profile else "LOCALHACK_PROFILE"
    if app or os.environ.get("LOCALHACK_APP"):
        pinned["app"] = "--app" if app else "LOCALHACK_APP"
    profile = profile or os.environ.get("LOCALHACK_PROFILE") or saved.get("profile") or base.get("profile") or "mac"
    app = app or os.environ.get("LOCALHACK_APP") or saved.get("app") or base.get("app") or "study-buddy"
    if "profile" not in pinned and saved.get("profile") and not (root / "profiles" / f"{profile}.yaml").exists():
        profile = base.get("profile") or "mac"  # a saved profile that was deleted since: fall back, don't fail

    models = default_models(root, profile)
    saved_models = saved.get("models") if isinstance(saved.get("models"), dict) else {}
    models.update({k: str(v) for k, v in saved_models.items() if k in ROLES and v})

    env_thinking = os.environ.get("LOCALHACK_THINKING", "").strip().lower()
    if env_thinking:
        pinned["thinking"] = "LOCALHACK_THINKING"
    thinking = env_thinking in TRUE if env_thinking else bool(saved.get("thinking"))

    # The env var wins so a container can point at Lemonade on its host without editing files.
    prof = _read_yaml(root / "profiles" / f"{profile}.yaml")
    url = os.environ.get("LOCALHACK_LEMONADE_URL") or base.get("lemonade_url") or prof.get("lemonade_url")
    url = str(url or DEFAULT_URL).rstrip("/")
    custom = prof.get("custom") or {}
    if not isinstance(custom, dict):
        raise ValueError(f"profiles/{profile}.yaml: custom must map model names to {{recipe, checkpoints, options}}")
    return Config(
        root=root,
        profile=profile,
        app=app,
        lemonade_url=url,
        models=models,
        thinking=thinking,
        voice=str(saved.get("voice") or ""),
        pinned=pinned,
        custom={str(k): v for k, v in custom.items() if isinstance(v, dict)},
    )
