"""Offline guard: the kit process refuses every outbound connection that doesn't stay on this machine or the local
network. "Your data never leaves the device" becomes something the page can show, not a promise.

`python -m kit` and `python -m kit.smoke` turn it on (LOCALHACK_OFFLINE=0 turns it off). Allowed:
- loopback, private and link-local addresses (Lemonade on this machine, host.docker.internal, the LAN);
- the host in `lemonade_url`, in case a team points it at another machine on purpose;
- unix sockets.
Everything else raises ConnectionRefusedError before a packet is sent, and is counted for /api/health.
Inbound connections (phones in LAN mode) are not outbound, so they are not affected. DNS lookups go through the
OS resolver, not Python sockets; the connection that would follow one is what gets refused.
"""

from __future__ import annotations

import collections
import ipaddress
import os
import socket
import threading
import time
from urllib.parse import urlparse

TRUE = {"1", "true", "yes", "on"}
LOCAL_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",  # private networks (RFC 1918): home and office LANs, Docker
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",  # shared address space: carrier NAT, Tailscale-style overlays
        "fc00::/7",  # IPv6 unique local
    )
]

_lock = threading.Lock()
_state = {"on": False, "blocked": 0, "since": None}
_recent: collections.deque = collections.deque(maxlen=20)
_allowed_hosts: set[str] = set()
_saved: tuple | None = None  # socket.socket.connect / connect_ex from before install()


def wanted() -> bool:
    return os.environ.get("LOCALHACK_OFFLINE", "1").strip().lower() in TRUE


def local(host: str) -> bool:
    """True for addresses that stay on this machine or the local network."""
    host = host.split("%", 1)[0]  # fe80::1%en0
    if host in _allowed_hosts or host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # a name here means the caller skipped DNS; refuse rather than guess
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # Not ip.is_private: that also says True for documentation and other special ranges that are not "this network".
    return ip.is_loopback or ip.is_link_local or any(ip in net for net in LOCAL_NETS if net.version == ip.version)


def _check(address) -> None:
    if not isinstance(address, tuple):
        return  # unix socket path
    host = str(address[0])
    if local(host):
        return
    with _lock:
        _state["blocked"] += 1
        _recent.append({"to": f"{host}:{address[1]}", "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    raise ConnectionRefusedError(f"offline guard: refused a connection to {host}:{address[1]} (not on this network)")


def _connect(self, address):
    _check(address)
    return _saved[0](self, address)


def _connect_ex(self, address):
    _check(address)
    return _saved[1](self, address)


def install(lemonade_url: str = "") -> None:
    """Turn the guard on for this process. Allows the Lemonade host (and its addresses) besides local ones."""
    global _saved
    host = urlparse(lemonade_url).hostname or ""
    if host:
        _allowed_hosts.add(host)
        try:
            _allowed_hosts.update(str(i[4][0]) for i in socket.getaddrinfo(host, None))
        except OSError:
            pass  # unresolvable now: local() still allows it by name
    with _lock:
        if _saved is None:
            _saved = (socket.socket.connect, socket.socket.connect_ex)
            socket.socket.connect = _connect
            socket.socket.connect_ex = _connect_ex
        _state["on"] = True
        _state["since"] = _state["since"] or time.strftime("%Y-%m-%d %H:%M:%S")


def uninstall() -> None:
    """Restore the sockets as they were before install() (smoke and tests run in a longer-lived process)."""
    global _saved
    with _lock:
        if _saved is not None:
            socket.socket.connect, socket.socket.connect_ex = _saved
            _saved = None
        _state["on"] = False


def status() -> dict:
    with _lock:
        return {**_state, "recent": list(_recent)}


def probe() -> bool:
    """True if a connection to a public address is refused in this process (used by smoke). Sends nothing when the
    guard works; TEST-NET-3 is never routed, so even without it nothing leaves the machine."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(("203.0.113.1", 443))
    except ConnectionRefusedError as e:
        return "offline guard" in str(e)
    except OSError:
        return False
    return False
