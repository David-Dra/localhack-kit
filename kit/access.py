"""LAN mode: open the kit from a phone or another computer on the same network.

`python -m kit --lan` (or LOCALHACK_LAN=1, which compose sets when LOCALHACK_BIND is set) does three things:
- listens on every interface;
- requires an access token from every client that is not this machine (loopback stays token-free): the first visit
  carries it as ?token=..., which is swapped for an HttpOnly cookie and removed from the address bar. API clients
  can send `Authorization: Bearer <token>` instead;
- serves HTTPS with a self-signed certificate, because phone browsers only allow the microphone on HTTPS. The phone
  warns about the certificate once.

The token comes from LOCALHACK_TOKEN, else runs/access-token (created on first use, readable only by you).
"""

from __future__ import annotations

import datetime as dt
import io
import ipaddress
import os
import secrets
import socket
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode, urlparse

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

COOKIE = "lk_access"
COOKIE_DAYS = 30
CERT_DAYS = 397  # browsers cap certificate lifetimes around 398 days
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
# The app manifest and its icons pass without the token: a browser fetches them without cookies (to install the kit
# on a phone's home screen), and they hold nothing private. Exact paths, so nothing else slips through.
PUBLIC = frozenset(
    {
        "/manifest.webmanifest",
        "/icons/icon.svg",
        "/icons/icon-192.png",
        "/icons/icon-512.png",
        "/icons/apple-touch-icon.png",
    }
)


@dataclass
class Access:
    token: str
    https: bool = True
    hosts: list[str] = field(default_factory=list)  # addresses a phone can use to reach this machine
    port: int = 8000

    def urls(self) -> list[str]:
        scheme = "https" if self.https else "http"
        return [f"{scheme}://{h}:{self.port}/?{urlencode({'token': self.token})}" for h in self.hosts]


def load_token(root: Path) -> str:
    env = os.environ.get("LOCALHACK_TOKEN", "").strip()
    if env:
        return env
    path = Path(root) / "runs" / "access-token"
    if path.is_file() and path.read_text().strip():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    return token


def _usable(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and not (a.is_loopback or a.is_link_local or a.is_unspecified)


def in_docker() -> bool:
    return os.path.exists("/.dockerenv")


def lan_addresses() -> list[str]:
    """LOCALHACK_LAN_HOSTS (comma-separated) plus this machine's IPv4 addresses on the local network. Inside Docker
    only LOCALHACK_LAN_HOSTS counts: the container's own addresses are unreachable from a phone."""
    found: list[str] = [h.strip() for h in os.environ.get("LOCALHACK_LAN_HOSTS", "").split(",") if h.strip()]
    if in_docker():
        return list(dict.fromkeys(found))
    # Not getaddrinfo(gethostname()): on macOS that can hang for minutes in an mDNS lookup.
    route = _route_address()
    if route:
        found.append(route)
    out: list[str] = []
    for h in found:
        if h not in out and (_usable(h) or not _is_ip(h)):
            out.append(h)
    return out


def _route_address() -> str | None:
    """The address this machine uses toward the network (the Wi-Fi/Ethernet IP). A UDP "connect" sends no packet."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return None


def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


# ---------- certificate ----------
def _names(hosts: list[str]) -> list[str]:
    host = socket.gethostname()
    names = ["localhost", "127.0.0.1", host, host.split(".")[0] + ".local", *hosts]
    return list(dict.fromkeys(n for n in names if n))


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def ensure_cert(root: Path, hosts: list[str]) -> tuple[Path, Path]:
    """runs/tls/cert.pem + key.pem, self-signed for this machine's names and addresses. Made again when a name is
    missing or it expires within 30 days."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder = Path(root) / "runs" / "tls"
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    wanted = _names(hosts)
    now = _now()
    if cert_path.is_file() and key_path.is_file():
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = {str(v) for v in san.get_values_for_type(x509.DNSName)}
        have |= {str(v) for v in san.get_values_for_type(x509.IPAddress)}
        if set(wanted) <= have and cert.not_valid_after_utc - now > dt.timedelta(days=30):
            return cert_path, key_path

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhack-kit (self-signed)")])
    alt = [x509.IPAddress(ipaddress.ip_address(n)) if _is_ip(n) else x509.DNSName(n) for n in wanted]
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=CERT_DAYS))
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    folder.mkdir(parents=True, exist_ok=True)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


# ---------- QR codes ----------
def qr_svg(text: str) -> str:
    import segno

    buf = io.BytesIO()
    qr = segno.make(text, error="m")  # omitsize: a viewBox instead of width/height, so CSS can size it
    qr.save(buf, kind="svg", border=2, xmldecl=False, svgns=True, omitsize=True, dark="#000")
    return buf.getvalue().decode()


def qr_terminal(text: str) -> str:
    import segno

    buf = io.StringIO()
    segno.make(text, error="l").terminal(out=buf, compact=True, border=1)
    return buf.getvalue()


# ---------- the gate ----------
DENIED_PAGE = Path(__file__).resolve().parent.parent / "web" / "access-denied.html"


def token_ok(access: Access, value: str | None) -> bool:
    return bool(value) and secrets.compare_digest(value.encode(), access.token.encode())


def socket_refusal(access: Access | None, client: str, headers, cookies) -> str | None:
    """Why a WebSocket handshake is refused, or None to accept. TokenGate is HTTP middleware and never sees
    WebSockets, so the socket endpoints call this themselves:
    - a browser always sends Origin, and a WebSocket ignores CORS: only the kit's own pages may open one, or any
      web page you visit could stream to the kit on localhost;
    - in LAN mode, everyone but this machine needs the access cookie (or a Bearer token), like every HTTP call."""
    origin = headers.get("origin")
    if origin and urlparse(origin).netloc != headers.get("host"):
        return f"WebSocket from another site ({origin}) refused"
    if access is None or client in LOOPBACK:
        return None
    auth = headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    if token_ok(access, cookies.get(COOKIE)) or token_ok(access, bearer):
        return None
    return "access token needed (LAN mode): open the kit with its access link"


class TokenGate(BaseHTTPMiddleware):
    def __init__(self, app, access: Access):
        super().__init__(app)
        self.access = access

    def _ok(self, value: str | None) -> bool:
        return token_ok(self.access, value)

    async def dispatch(self, request: Request, call_next):
        client = request.client.host if request.client else ""
        if client in LOOPBACK or (request.url.path in PUBLIC and request.method in ("GET", "HEAD")):
            return await call_next(request)
        query_token = request.query_params.get("token")
        if self._ok(query_token):
            rest = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
            target = request.url.path + (f"?{urlencode(rest)}" if rest else "")
            resp = RedirectResponse(target, status_code=303)  # the token leaves the address bar and history
            resp.set_cookie(
                COOKIE,
                self.access.token,
                max_age=COOKIE_DAYS * 86400,
                httponly=True,
                samesite="strict",
                secure=self.access.https,
            )
            return resp
        auth = request.headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        if self._ok(request.cookies.get(COOKIE)) or self._ok(bearer):
            return await call_next(request)
        if "text/html" in request.headers.get("accept", ""):
            return HTMLResponse(DENIED_PAGE.read_text(encoding="utf-8"), status_code=401)
        return JSONResponse({"error": "access token needed (LAN mode): open the kit with its access link"}, 401)
