import datetime as dt
import os
import stat

import pytest
from cryptography import x509
from fastapi.testclient import TestClient

from kit import __main__ as entry
from kit import access
from kit.server import create_app

TOKEN = "s3cret-token"
PHONE = ("192.168.1.50", 50123)


@pytest.fixture
def gate():
    return access.Access(TOKEN, https=True, hosts=["192.168.1.20"], port=8000)


def phone(cfg, gate, **kw) -> TestClient:
    return TestClient(create_app(cfg, access=gate), client=PHONE, base_url="https://testserver", **kw)


# ---------- token gate ----------
def test_this_machine_needs_no_token(cfg, gate):
    local = TestClient(create_app(cfg, access=gate), client=("127.0.0.1", 50000))
    assert local.get("/api/health").status_code == 200


def test_other_devices_need_the_token(cfg, gate):
    c = phone(cfg, gate)
    r = c.get("/api/health")
    assert r.status_code == 401 and "access token" in r.json()["error"]
    page = c.get("/", headers={"accept": "text/html"})
    assert page.status_code == 401 and "📱 Phone" in page.text
    assert c.get("/api/health", headers={"authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/?token=wrong").status_code == 401


def test_token_link_becomes_a_cookie_and_leaves_the_url(cfg, gate):
    c = phone(cfg, gate, follow_redirects=False)
    r = c.get(f"/?token={TOKEN}&session=abc")
    assert r.status_code == 303 and r.headers["location"] == "/?session=abc"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" in cookie
    assert c.get("/api/health").status_code == 200  # the cookie now opens everything


def test_the_app_manifest_and_icons_open_without_the_token_and_nothing_else_does(cfg, gate):
    """A phone fetches the manifest without cookies when it adds the kit to its home screen."""
    c = phone(cfg, gate)
    r = c.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    assert "token" not in r.text  # no secret in what is public
    for path in sorted(access.PUBLIC - {"/manifest.webmanifest"}):
        assert c.get(path).status_code == 200, path
    for path in ("/icons/../index.html", "/icons/", "/manifest.webmanifest/../app.js", "/app.js", "/style.css"):
        assert c.get(path).status_code == 401, path
    assert c.post("/manifest.webmanifest").status_code == 401


def test_the_access_page_can_sign_in_an_installed_app(cfg, gate):
    """An app on an iPhone's home screen keeps its own cookies, so the access page takes the link or token."""
    page = phone(cfg, gate).get("/", headers={"accept": "text/html"}).text
    assert 'id="sign-in"' in page and "/?token=${encodeURIComponent(token)}" in page


def test_bearer_token_for_api_clients(cfg, gate):
    r = phone(cfg, gate).get("/api/health", headers={"authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200


def test_access_endpoint(cfg, gate):
    local = TestClient(create_app(cfg, access=gate), client=("127.0.0.1", 50000))
    info = local.get("/api/access").json()
    assert info["lan"] and info["urls"] == [f"https://192.168.1.20:8000/?token={TOKEN}"]
    assert info["qr"][0].startswith("<svg")
    assert TestClient(create_app(cfg)).get("/api/access").json() == {"lan": False}


# ---------- token, addresses, certificate ----------
def test_token_is_created_once_and_private(tmp_path):
    first = access.load_token(tmp_path)
    assert len(first) >= 30 and access.load_token(tmp_path) == first
    mode = stat.S_IMODE(os.stat(tmp_path / "runs" / "access-token").st_mode)
    assert mode == 0o600


def test_token_from_env_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALHACK_TOKEN", "from-env")
    assert access.load_token(tmp_path) == "from-env"
    assert not (tmp_path / "runs" / "access-token").exists()


def test_lan_addresses_env_first_then_the_route(monkeypatch):
    monkeypatch.setattr(access, "in_docker", lambda: False)
    monkeypatch.setenv("LOCALHACK_LAN_HOSTS", "10.0.0.7, kitbox.local, 10.0.0.7")
    monkeypatch.setattr(access, "_route_address", lambda: "192.168.1.20")
    assert access.lan_addresses() == ["10.0.0.7", "kitbox.local", "192.168.1.20"]


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.3.3", "0.0.0.0", "fe80::1"])
def test_lan_addresses_skip_unreachable(monkeypatch, ip):
    monkeypatch.setattr(access, "in_docker", lambda: False)
    monkeypatch.setattr(access, "_route_address", lambda: ip)
    assert access.lan_addresses() == []


def test_lan_addresses_in_docker_only_trust_the_env(monkeypatch):
    monkeypatch.setattr(access, "in_docker", lambda: True)
    assert access.lan_addresses() == []
    monkeypatch.setenv("LOCALHACK_LAN_HOSTS", "192.168.1.20")
    assert access.lan_addresses() == ["192.168.1.20"]


def _sans(path) -> set[str]:
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return {str(v) for v in san.get_values_for_type(x509.DNSName) + san.get_values_for_type(x509.IPAddress)}


def test_certificate_covers_the_addresses_and_is_reused(tmp_path):
    cert, key = access.ensure_cert(tmp_path, ["192.168.1.20"])
    assert {"localhost", "127.0.0.1", "192.168.1.20"} <= _sans(cert)
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    before = cert.read_bytes()
    access.ensure_cert(tmp_path, ["192.168.1.20"])
    assert cert.read_bytes() == before  # same names: kept, so the phone's exception keeps working
    access.ensure_cert(tmp_path, ["10.0.0.9"])
    assert "10.0.0.9" in _sans(cert)  # new network: made again


def test_certificate_renewed_before_it_expires(tmp_path, monkeypatch):
    cert, _ = access.ensure_cert(tmp_path, [])
    before = cert.read_bytes()
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=access.CERT_DAYS - 10)
    monkeypatch.setattr(access, "_now", lambda: later)
    access.ensure_cert(tmp_path, [])
    assert cert.read_bytes() != before


# ---------- python -m kit --lan ----------
def test_lan_flag_listens_everywhere(monkeypatch):
    assert entry.parse(["--lan"]).host == "0.0.0.0"
    monkeypatch.setenv("LOCALHACK_LAN", "1")
    assert entry.parse([]).lan and entry.parse([]).host == "0.0.0.0"


def test_main_lan_serves_https_with_the_gate(monkeypatch, root, capsys):
    seen = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kw: seen.update(kw, app=app))
    monkeypatch.setattr(entry, "load_config", lambda **kw: __import__("kit.config").config.load_config(root=root))
    monkeypatch.setattr(access, "lan_addresses", lambda: ["192.168.1.20"])
    monkeypatch.setattr(access, "in_docker", lambda: False)
    monkeypatch.setenv("LOCALHACK_TOKEN", TOKEN)
    entry.main(["--lan"])
    assert seen["host"] == "0.0.0.0"
    assert seen["ssl_certfile"].endswith("cert.pem") and seen["ssl_keyfile"].endswith("key.pem")
    out = capsys.readouterr().out
    assert f"https://192.168.1.20:8000/?token={TOKEN}" in out
    blocked = TestClient(seen["app"], client=PHONE).get("/api/health")
    assert blocked.status_code == 401
