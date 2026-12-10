"""Repo conventions as tests, so drift fails right in pytest (no CI needed)."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

from kit import prompts
from kit.apps import ENTRIES, UIS, _load
from kit.capabilities import CAPABILITIES

ROOT = Path(__file__).resolve().parents[1]
CLOUD_HOSTS = ("api.openai.com", "anthropic.com", "googleapis.com")
MAX_PY_STRING = 200


def tracked_files() -> list[Path]:
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [ROOT / p for p in out.decode().split("\0") if p and (ROOT / p).is_file()]


APP_DIRS = sorted(p.parent for p in (ROOT / "apps").glob("*/app.yaml"))


@pytest.mark.parametrize("app_dir", APP_DIRS, ids=lambda p: p.name)
def test_every_app_loads_with_known_entry_ui_and_prompts(app_dir):
    app = _load(app_dir)
    assert app.entry in ENTRIES and app.ui in UIS
    assert app.prompts, f"{app_dir.name} has no prompts/*.md"
    assert "system" in app.prompts, f"{app_dir.name} needs prompts/system.md (the default prompt)"
    if app.entry == "agent":
        assert (app_dir / "tools.py").is_file(), f"{app_dir.name} is an agent app without tools.py"


def _strict_problems(node: dict, where: str) -> list[str]:
    """Strict json_schema rules: every object lists all its properties as required and allows no others."""
    problems = []
    if node.get("type") == "object" or "properties" in node:
        props = node.get("properties", {})
        if set(node.get("required", [])) != set(props):
            problems.append(f"{where}: required must list every property")
        if node.get("additionalProperties") is not False:
            problems.append(f"{where}: needs additionalProperties: false")
        for name, sub in props.items():
            problems += _strict_problems(sub, f"{where}.{name}")
    if isinstance(node.get("items"), dict):
        problems += _strict_problems(node["items"], f"{where}[]")
    return problems


SCHEMAS = sorted((ROOT / "apps").glob("*/prompts/*.schema.json"))


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: f"{p.parts[-3]}/{p.name}")
def test_every_schema_is_strict_and_belongs_to_a_prompt(path):
    schema = prompts.schema(path.parent.parent, path.name.removesuffix(".schema.json"))
    assert (path.parent / path.name.replace(".schema.json", ".md")).is_file(), f"{path.name} has no prompt"
    assert not _strict_problems(schema, path.name)


def _docstrings(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def test_no_prompt_text_in_python():
    """Prompts live in apps/<name>/prompts/*.md. A long string literal in kit/ is probably a prompt."""
    offenders = []
    for py in sorted((ROOT / "kit").rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        docs = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                if len(node.value) > MAX_PY_STRING:
                    offenders.append(f"{py.relative_to(ROOT)}:{node.lineno} ({len(node.value)} chars)")
    assert not offenders, "move these strings into a prompts/*.md file: " + ", ".join(offenders)


def test_no_cloud_api_hosts_in_code():
    code_dirs = ("kit", "apps", "web", "tools", "scripts")
    hits = []
    for f in tracked_files():
        rel = f.relative_to(ROOT)
        if rel.parts[0] not in code_dirs:
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{rel}: {h}" for h in CLOUD_HOSTS if h in text]
    assert not hits, "everything runs against Lemonade on this machine: " + ", ".join(hits)


def test_no_links_to_removed_personal_docs():
    # Personal agent routing and build notes live outside the repo; nothing may point at them again.
    removed = ("docs/routing.md", "docs/design.md", "docs/plan.md")
    text_kinds = (".md", ".py", ".sh", ".ps1", ".yaml", ".yml", ".json", ".html", ".js")
    hits = []
    for f in tracked_files():
        if f == Path(__file__) or f.suffix not in text_kinds:
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{f.relative_to(ROOT)}: {d}" for d in removed if d in text]
    assert not any((ROOT / d).exists() for d in removed), "personal notes are back in the repo"
    assert not hits, "links to removed personal docs: " + ", ".join(hits)


@pytest.mark.parametrize("name", sorted(CAPABILITIES))
def test_every_capability_has_a_test_file(name):
    assert (ROOT / "tests" / f"test_{name}.py").is_file(), f"add tests/test_{name}.py for capability '{name}'"


def test_no_crlf_except_ps1():
    def text(data: bytes) -> bool:  # git's own test: a NUL byte in the first 8000 means binary (PNG, PDF streams)
        return b"\0" not in data[:8000]

    bad = [
        str(f.relative_to(ROOT))
        for f in tracked_files()
        if f.suffix.lower() != ".ps1" and text(data := f.read_bytes()[:1_000_000]) and b"\r\n" in data
    ]
    assert not bad, "CRLF line endings (only *.ps1 may have them): " + ", ".join(bad)


def test_docker_keeps_the_app_local_and_secrets_out():
    import yaml

    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    kit = compose["services"]["kit"]
    # This machine only by default; publishing it wider (LOCALHACK_BIND) must switch on LAN mode (token + HTTPS).
    assert all(str(p).startswith("${LOCALHACK_BIND:-127.0.0.1}:") for p in kit["ports"]), kit["ports"]
    assert kit["environment"]["LOCALHACK_LAN"] == "${LOCALHACK_BIND:+1}", "a LAN bind needs the token gate"
    assert "host.docker.internal" in kit["environment"]["LOCALHACK_LEMONADE_URL"], "Lemonade runs on the host"
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    for must in (".env", ".git", ".venv", "runs", ".board"):
        assert must in ignored, f".dockerignore must exclude {must}"
    assert "USER kit" in (ROOT / "Dockerfile").read_text(encoding="utf-8"), "the container must not run as root"


def test_no_network_in_tests():
    import socket

    with pytest.raises(OSError, match="tests must not use the network"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)  # TEST-NET-1: never routed
