from kit import __main__ as entry


def test_host_defaults_to_this_machine_only():
    assert entry.parse([]).host == "127.0.0.1"
    assert entry.parse([]).port == 8000


def test_host_from_env_and_arg(monkeypatch):
    monkeypatch.setenv("LOCALHACK_HOST", "0.0.0.0")
    assert entry.parse([]).host == "0.0.0.0"
    assert entry.parse(["--host", "127.0.0.1"]).host == "127.0.0.1"  # the flag wins


def test_main_passes_host_and_port_to_uvicorn(monkeypatch, root):
    seen = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setattr(entry, "load_config", lambda **kw: __import__("kit.config").config.load_config(root=root))
    entry.main(["--host", "0.0.0.0", "--port", "8123"])
    assert seen["host"] == "0.0.0.0" and seen["port"] == 8123
