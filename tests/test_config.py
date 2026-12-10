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


def test_unknown_profile_raises(root):
    with pytest.raises(ValueError) as exc:
        load_config(profile="nope", root=root)
    msg = str(exc.value)
    assert "nope" in msg
    assert "cpu" in msg and "mac" in msg
