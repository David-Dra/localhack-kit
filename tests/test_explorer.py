"""web/explorer.js is a hand-written cheatsheet: these keep it in step with the code it describes."""

import re
from pathlib import Path

import yaml
from fastapi.routing import APIRoute, APIWebSocketRoute

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "web" / "explorer.js").read_text(encoding="utf-8")


def test_every_app_type_has_a_card():
    from kit.capabilities import CAPABILITIES

    for name in CAPABILITIES:
        assert f'name: "{name}"' in JS, f"explorer.js: no card for entry '{name}'"


def test_every_example_app_has_a_card():
    apps = [p.name for p in (ROOT / "apps").iterdir() if (p / "app.yaml").is_file() and not p.name.startswith("_")]
    assert apps
    for name in apps:
        assert f'name: "{name}"' in JS, f"explorer.js: no card for apps/{name}"


def test_every_toolbox_tool_is_in_the_table():
    from kit.toolbox import CATALOG

    for name in CATALOG:
        assert f'["`{name}`"' in JS, f"explorer.js: 🛠 tool '{name}' missing"


def test_every_kit_api_route_is_in_the_table(cfg):
    from kit.server import create_app

    routes = []
    for r in create_app(cfg).routes:
        if isinstance(r, APIRoute) and r.path.startswith("/api"):
            routes += [f"{m} {r.path}" for m in sorted(r.methods - {"HEAD"})]
        elif isinstance(r, APIWebSocketRoute):
            routes.append(f"WS {r.path}")
    assert len(routes) > 50
    missing = [r for r in routes if f'["`{r}`"' not in JS]
    assert not missing, f"explorer.js: kit API routes missing: {missing}"


def test_the_profiles_models_match_the_yaml_files():
    block = JS[JS.index("const PROFILES = {") : JS.index("const ROLE_NAMES")]
    shown = {
        name: dict(re.findall(r'(\w+): "([^"]+)"', models))
        for name, models in re.findall(r"^ {4}(\w+): \{.*?models: \{(.*?)\}", block, re.S | re.M)
    }
    profiles = (ROOT / "profiles").glob("*.yaml")
    files = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8"))["models"] for p in profiles}
    assert shown == files
