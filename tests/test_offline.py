import socket

import pytest
from fastapi.testclient import TestClient

from kit import offline
from kit.server import create_app


@pytest.fixture
def guard(monkeypatch):
    """The guard on for one test, then the sockets exactly as before (the conftest network guard underneath)."""
    monkeypatch.setattr(offline, "_allowed_hosts", set())
    monkeypatch.setattr(offline, "_state", {"on": False, "blocked": 0, "since": None})
    offline._recent.clear()
    yield offline
    offline.uninstall()


@pytest.mark.parametrize(
    ("host", "ok"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("192.168.178.78", True),  # the LAN
        ("10.0.0.5", True),
        ("172.17.0.1", True),  # Docker bridge
        ("192.168.65.254", True),  # Docker Desktop's host.docker.internal
        ("169.254.10.1", True),
        ("fe80::1%en0", True),
        ("::ffff:192.168.1.2", True),
        ("1.1.1.1", False),
        ("203.0.113.1", False),  # documentation range: ipaddress calls it private, it is not this network
        ("198.51.100.7", False),
        ("8.8.8.8", False),
        ("2606:4700::1111", False),
        ("api.openai.com", False),
    ],
)
def test_what_counts_as_local(host, ok):
    assert offline.local(host) is ok


def test_public_connections_are_refused_and_counted(guard):
    guard.install("http://localhost:13305/api/v1")
    with pytest.raises(ConnectionRefusedError, match="offline guard"):
        socket.create_connection(("1.1.1.1", 443), timeout=1)
    s = socket.socket()
    assert s.connect_ex is not None
    with pytest.raises(ConnectionRefusedError):
        s.connect_ex(("8.8.8.8", 53))
    s.close()
    st = guard.status()
    assert st["on"] and st["blocked"] == 2 and st["recent"][-1]["to"] == "8.8.8.8:53"


def test_this_machine_still_works(guard):
    guard.install("http://localhost:13305/api/v1")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    with socket.create_connection(server.getsockname(), timeout=1):
        pass
    server.close()
    assert guard.status()["blocked"] == 0


def test_local_network_passes_the_guard(guard):
    guard.install("http://localhost:13305/api/v1")
    # the guard lets it through; what stops it here is the test suite's own no-network rule underneath
    with pytest.raises(OSError, match="tests must not use the network"):
        socket.create_connection(("192.168.1.20", 13305), timeout=1)


def test_a_remote_lemonade_the_team_configured_is_allowed(guard, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("198.51.100.7", 0))])
    guard.install("http://gpu-box.example:13305/api/v1")
    assert guard.local("gpu-box.example") and guard.local("198.51.100.7")
    with pytest.raises(OSError, match="tests must not use the network"):
        socket.create_connection(("198.51.100.7", 13305), timeout=1)


def test_uninstall_restores_the_sockets(guard):
    before = socket.socket.connect
    guard.install()
    assert socket.socket.connect is not before
    guard.install()  # twice is fine
    guard.uninstall()
    assert socket.socket.connect is before and not guard.status()["on"]


def test_probe_proves_it(guard):
    assert not guard.probe()  # off: the suite's own guard stops it, not ours
    guard.install()
    assert guard.probe()


def test_off_switch(monkeypatch):
    assert offline.wanted()
    monkeypatch.setenv("LOCALHACK_OFFLINE", "0")
    assert not offline.wanted()


def test_health_reports_the_guard(cfg, guard, lemonade):
    import httpx

    lemonade(lambda r: httpx.Response(200, json={"object": "list", "data": []}))
    guard.install()
    guard.probe()
    body = TestClient(create_app(cfg)).get("/api/health").json()
    assert body["offline"]["on"] and body["offline"]["blocked"] == 1
    assert body["offline"]["recent"][0]["to"] == "203.0.113.1:443"
