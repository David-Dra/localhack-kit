import pytest

from kit.config import ROLES, load_config


def test_load_default(root):
    cfg = load_config(root=root)
    assert cfg.profile == "mac"
    assert cfg.app == "study-buddy"
    assert cfg.models["chat"] == "mac-chat"
    assert cfg.lemonade_url == "http://localhost:13305/api/v1"
    assert set(ROLES) <= set(cfg.models)


def test_env_overrides_file(root, monkeypatch):
    monkeypatch.setenv("LOCALHACK_PROFILE", "cpu")
    monkeypatch.setenv("LOCALHACK_APP", "snap-sort")
    cfg = load_config(root=root)
    assert cfg.profile == "cpu"
    assert cfg.app == "snap-sort"
    assert cfg.models["chat"] == "cpu-chat"
    assert cfg.lemonade_url == "http://127.0.0.1:9999/api/v1"


def test_lemonade_url_env_overrides_profile_and_config(root, monkeypatch):
    (root / "config.yaml").write_text("profile: mac\nlemonade_url: http://127.0.0.1:1111/api/v1\n")
    assert load_config(root=root).lemonade_url == "http://127.0.0.1:1111/api/v1"
    monkeypatch.setenv("LOCALHACK_LEMONADE_URL", "http://host.docker.internal:13305/api/v1/")
    assert load_config(root=root).lemonade_url == "http://host.docker.internal:13305/api/v1"
    monkeypatch.setenv("LOCALHACK_LEMONADE_URL", "")  # empty = not set (compose passes empty values)
    assert load_config(root=root).lemonade_url == "http://127.0.0.1:1111/api/v1"


def test_arg_overrides_env(root, monkeypatch):
    monkeypatch.setenv("LOCALHACK_PROFILE", "cpu")
    monkeypatch.setenv("LOCALHACK_APP", "snap-sort")
    cfg = load_config(profile="mac", app="voice-notes", root=root)
    assert cfg.profile == "mac"
    assert cfg.app == "voice-notes"
    assert cfg.models["chat"] == "mac-chat"


def test_bench_models(root):
    from kit.config import ROOT, available_profiles, bench_models

    assert bench_models(root, "mac") == []  # the test profiles have none
    (root / "profiles" / "cpu.yaml").write_text("models: {chat: a}\nbench: [a-GGUF, b-GGUF, a-GGUF]\n")
    assert bench_models(root, "cpu") == ["a-GGUF", "b-GGUF"]
    (root / "profiles" / "cpu.yaml").write_text("bench: a-GGUF\n")
    with pytest.raises(ValueError, match="must be a list"):
        bench_models(root, "cpu")
    # the shipped profiles: each has a bench list of real-looking names, none repeated
    for p in available_profiles(ROOT):
        names = bench_models(ROOT, p)
        assert names and all(n and " " not in n for n in names), p


def test_unknown_profile_raises(root):
    with pytest.raises(ValueError) as exc:
        load_config(profile="nope", root=root)
    msg = str(exc.value)
    assert "nope" in msg
    assert "cpu" in msg and "mac" in msg


def test_shipped_custom_models_can_be_pulled():
    # setup turns each `custom:` entry into `lemonade pull user.NAME --recipe R --checkpoint T CK --label L`;
    # a typo here would only show up on the day, offline.
    from pathlib import Path

    import yaml

    labels = {"chat", "coding", "embeddings", "reasoning", "reranking", "tool-calling", "vision"}
    for path in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
        prof = yaml.safe_load(path.read_text())
        listed = {*prof["models"].values(), *(prof.get("big") or []), *(prof.get("bench") or [])}
        for name, c in (prof.get("custom") or {}).items():
            assert c["recipe"] in {"llamacpp", "sd-cpp", "whispercpp", "flm"}, (path.name, name)
            assert "main" in c["checkpoints"], (path.name, name)
            assert all(":" in ck and "/" in ck for ck in c["checkpoints"].values()), (path.name, name)
            assert set(c.get("labels") or []) <= labels, (path.name, name)
            assert c["recipe"] != "llamacpp" or "chat" in c.get("labels", []), (path.name, name)  # else no picker
            assert name in listed, f"{path.name}: custom model {name} is in no list, so setup never pulls it"
