"""The settings page's backend: what can be changed while the kit runs, saved per machine in runs/settings.json.

Changeable (saved, and applied at once to the running server's Config, which every request reads):
  profile   which profiles/<name>.yaml supplies the default models (its lemonade_url applies at the next start)
  app       the app the main page opens first
  models    a model per role on top of the profile; only models Lemonade has downloaded (no runtime downloads)
  thinking  let thinking models reason before answering
  voice     kokoro voice for apps without their own `voice:`
  toolbox   which shared tools (kit/toolbox.py) the 🛠 switch offers; saved as the list that is off
  homebase_check_minutes  how often Homebase's heartbeat looks for news while the server runs (0 = off, default 15)
Shown but not changeable here: the Lemonade URL, the offline guard and LAN mode. They are fixed when the server starts
(command line / env), and a web page must not be able to turn off the guard that keeps data on this machine.
A --profile / --app flag or LOCALHACK_PROFILE / LOCALHACK_APP / LOCALHACK_THINKING still wins at the next start; the
page says so (Config.pinned).
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from kit import homebase, llm, offline, toolbox
from kit.apps import list_apps
from kit.capabilities import voice
from kit.config import ROLES, SETTINGS_FILE, Config, available_profiles, default_models, read_settings

# Lemonade's label for the models that can fill each role.
ROLE_LABELS = {
    "chat": "chat",
    "vision": "vision",
    "embed": "embeddings",
    "rerank": "reranking",
    "stt": "transcription",
    "tts": "tts",
    "image": "image",
    "edit": "edit",  # Lemonade's own edit models; the profile's custom: models count too (see _choices)
}
ROLE_NAMES = {
    "chat": "Chat (answers, agents, filing)",
    "vision": "Vision (photos)",
    "embed": "Embeddings (search)",
    "rerank": "Reranker (orders search hits)",
    "stt": "Speech to text",
    "tts": "Text to speech",
    "image": "Image generation",
    "edit": "Picture editing (✏️ Edit)",
}
# kokoro-v1.0 voices: first letter = language (a American, b British English), second = female / male.
VOICES = (
    "af_heart", "af_bella", "af_nicole", "af_sarah", "af_sky", "af_nova", "af_river", "af_jessica", "af_kore",
    "am_michael", "am_adam", "am_eric", "am_liam", "am_onyx", "am_puck", "am_echo", "am_fenrir",
    "bf_emma", "bf_isabella", "bf_alice", "bf_lily", "bm_george", "bm_lewis", "bm_daniel", "bm_fable",
)  # fmt: skip

_lock = threading.Lock()


def path(cfg: Config) -> Path:
    return cfg.root / SETTINGS_FILE


def _choices(cfg: Config) -> tuple[dict[str, list[str]], str | None]:
    """Downloaded models per role (by Lemonade label); error text when Lemonade can't be asked."""
    try:
        info = llm.downloaded_model_info(cfg)
    except llm.LemonadeError as e:
        return {r: [] for r in ROLES}, str(e)

    def fits(m: dict, role: str) -> bool:
        if m["labels"] is None or ROLE_LABELS[role] in m["labels"]:
            return True
        # A custom image model the profile registers for editing is labelled only "image" by Lemonade.
        return role == "edit" and m["id"] in cfg.custom and "image" in m["labels"]

    return {role: sorted(m["id"] for m in info if fits(m, role)) for role in ROLES}, None


def view(cfg: Config) -> dict:
    """Everything the page shows."""
    saved = read_settings(cfg.root)
    defaults = default_models(cfg.root, cfg.profile)
    choices, error = _choices(cfg)
    apps = []
    for a in list_apps(cfg.root):
        apps.append(
            {
                "name": a.name,
                "title": a.title,
                "entry": a.entry,
                "models": a.models,  # app.yaml overrides: these win over the roles below for that app
                "voice": a.options.get("voice"),
                "hands_free": bool(a.options.get("hands_free")),
            }
        )
    return {
        "profile": cfg.profile,
        "profiles": available_profiles(cfg.root),
        "app": cfg.app,
        "apps": apps,
        "roles": [
            {
                "role": r,
                "name": ROLE_NAMES[r],
                "model": cfg.models.get(r, ""),
                "default": defaults.get(r, ""),
                "choices": choices[r],
                "label": ROLE_LABELS[r],
            }
            for r in ROLES
        ],
        "thinking": llm.thinking_allowed(cfg),
        "voice": cfg.voice or voice.DEFAULT_VOICE,
        "voices": list(VOICES),
        "toolbox": [
            {"name": n, "about": about, "needs": toolbox.NEEDS.get(n), "on": n not in toolbox.disabled(cfg)}
            for n, about in toolbox.CATALOG.items()
        ],
        "homebase_check_minutes": homebase.check_minutes(cfg.root),
        "homebase_check_max": homebase.MAX_CHECK_MINUTES,
        "pinned": cfg.pinned,
        "saved": saved,
        "file": str(path(cfg)),
        "lemonade": {"url": cfg.lemonade_url, "error": error},
        "offline": offline.status(),
    }


def update(cfg: Config, changes: dict) -> dict:
    """Check `changes`, save them to runs/settings.json and apply them to `cfg` in place. Raises ValueError with a
    message for the page when a value isn't allowed; nothing is saved then."""
    unknown = set(changes) - {"profile", "app", "models", "thinking", "voice", "toolbox", "homebase_check_minutes"}
    if unknown:
        raise ValueError(f"unknown setting(s): {', '.join(sorted(unknown))}")
    with _lock:
        saved = read_settings(cfg.root)
        profile, models = cfg.profile, dict(cfg.models)

        if "profile" in changes:
            profile = str(changes["profile"])
            if profile not in available_profiles(cfg.root):
                raise ValueError(f"unknown profile '{profile}' (profiles: {', '.join(available_profiles(cfg.root))})")
            saved["profile"] = profile
            # A new profile brings its own defaults; models picked on this page stay picked.
            models = default_models(cfg.root, profile)
            models.update({k: v for k, v in (saved.get("models") or {}).items() if k in ROLES and v})

        if "app" in changes:
            app = str(changes["app"])
            names = [a.name for a in list_apps(cfg.root)]
            if app not in names:
                raise ValueError(f"unknown app '{app}' (apps: {', '.join(names)})")
            saved["app"] = app

        if "models" in changes:
            picked = changes["models"]
            if not isinstance(picked, dict) or set(picked) - set(ROLES):
                raise ValueError(f"models must map roles ({', '.join(ROLES)}) to model names")
            wanted = {r: str(m or "") for r, m in picked.items()}
            if any(wanted.values()):
                have = set(llm.downloaded_models(cfg))  # LemonadeError -> 503: can't check, so don't save
                missing = sorted({m for m in wanted.values() if m and m not in have})
                if missing:
                    raise ValueError(
                        f"not downloaded: {', '.join(missing)}. Pull it first (lemonade pull <model>): the kit never "
                        "lets Lemonade download a model while it runs."
                    )
            defaults = default_models(cfg.root, profile)
            mine = {k: v for k, v in (saved.get("models") or {}).items() if k in ROLES and v}
            for role, model in wanted.items():
                if model and model != defaults.get(role):
                    mine[role] = model
                else:  # "" or the default itself: back to the profile's model
                    mine.pop(role, None)
                models[role] = model or defaults.get(role, "")
            saved["models"] = mine

        if "thinking" in changes:
            if not isinstance(changes["thinking"], bool):
                raise ValueError("thinking must be true or false")
            if "thinking" in cfg.pinned:
                raise ValueError("LOCALHACK_THINKING is set for this run and decides; unset it to use this switch")
            saved["thinking"] = changes["thinking"]

        if "voice" in changes:
            name = str(changes["voice"] or "")
            if name and not voice.VOICE_NAME.match(name):
                raise ValueError(f"'{name}' is not a kokoro voice name (like af_heart)")
            saved["voice"] = name

        if "toolbox" in changes:  # {tool name: on?}; the ones off are saved, so new tools start on
            picked = changes["toolbox"]
            if not isinstance(picked, dict) or not all(isinstance(v, bool) for v in picked.values()):
                raise ValueError("toolbox must map tool names to true or false")
            unknown_tools = sorted(set(picked) - set(toolbox.CATALOG))
            if unknown_tools:
                raise ValueError(f"unknown tool(s): {', '.join(unknown_tools)}")
            off = {str(n) for n in saved.get("toolbox_off") or []}
            off |= {n for n, on in picked.items() if not on}
            off -= {n for n, on in picked.items() if on}
            saved["toolbox_off"] = sorted(off)

        if "homebase_check_minutes" in changes:  # read by the running heartbeat on its next tick (kit/homebase.py)
            minutes = changes["homebase_check_minutes"]
            top = homebase.MAX_CHECK_MINUTES
            if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= top:
                raise ValueError(f"homebase_check_minutes must be a whole number from 0 (off) to {top}")
            saved["homebase_check_minutes"] = minutes

        file = path(cfg)
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, file)

        # Apply only what changed: requests read cfg, so the next one uses the new values (models dict in place).
        cfg.profile = profile
        cfg.models.clear()
        cfg.models.update(models)
        if "app" in changes:
            cfg.app = saved["app"]
        if "thinking" in changes:
            cfg.thinking = saved["thinking"]
        if "voice" in changes:
            cfg.voice = saved["voice"]
        # cfg.pinned stays: a --profile / --app flag applies again at the next start, and the page keeps saying so.
    return view(cfg)
