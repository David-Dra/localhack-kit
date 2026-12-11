"""python -m kit [--profile P] [--app A] [--host H] [--port 8000] [--lan] [--online]  ->  http://127.0.0.1:8000"""

from __future__ import annotations

import argparse
import os
import sys

import uvicorn

from kit import access, offline, web
from kit.config import load_config
from kit.server import create_app

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
TRUE = {"1", "true", "yes", "on"}


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m kit", description="Run the localhack-kit web app.")
    p.add_argument("--profile", help="machine profile in profiles/ (default: config.yaml)")
    p.add_argument("--app", help="app selected in the Workspace's Apps view (default: config.yaml)")
    p.add_argument(
        "--host",
        default=os.environ.get("LOCALHACK_HOST") or None,
        help="address to listen on (default 127.0.0.1, or 0.0.0.0 with --lan; env LOCALHACK_HOST)",
    )
    p.add_argument("--port", type=int, default=8000)
    p.add_argument(
        "--lan",
        action="store_true",
        default=os.environ.get("LOCALHACK_LAN", "").strip().lower() in TRUE,
        help="open it to phones on this network: access token + self-signed HTTPS (env LOCALHACK_LAN=1)",
    )
    p.add_argument(
        "--online",
        action="store_true",
        default=web.enabled(),
        help="let tools read web pages and search the web (read_url, web_search, the web-agent app); turns the "
        "offline guard off. Model calls still go only to Lemonade (env LOCALHACK_WEB=1)",
    )
    args = p.parse_args(argv)
    args.host = args.host or ("0.0.0.0" if args.lan else "127.0.0.1")
    return args


def main(argv: list[str] | None = None) -> None:
    # Show each line at once even when the output is a pipe or a file (docker compose logs, an editor's run
    # button): otherwise the phone link and QR code of --lan stay in Python's buffer.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    args = parse(argv)
    cfg = load_config(profile=args.profile, app=args.app)
    print(f"localhack-kit: profile={cfg.profile} app={cfg.app} lemonade={cfg.lemonade_url}")
    tls: dict = {}
    gate = None
    if args.lan:
        public_port = int(os.environ.get("LOCALHACK_PUBLIC_PORT") or args.port)  # Docker may publish another port
        gate = access.Access(access.load_token(cfg.root), https=True, hosts=access.lan_addresses(), port=public_port)
        cert, key = access.ensure_cert(cfg.root, gate.hosts)
        tls = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
        print(f"LAN mode: https on port {public_port}, access token required from other devices.")
        for url in gate.urls():
            print(f"  phone: {url}")
        if gate.urls():
            print(access.qr_terminal(gate.urls()[0]))
        else:
            print("  No network address found: set LOCALHACK_LAN_HOSTS to this machine's Wi-Fi IP")
            print("  (macOS: ipconfig getifaddr en0, Windows: ipconfig, Linux: hostname -I).")
        print("  The phone warns about the self-signed certificate once: Show details / Advanced, then continue.")
        if access.in_docker():  # Docker hides the browser's real address, so this machine needs the token too
            local = access.Access(gate.token, hosts=["127.0.0.1"], port=public_port).urls()[0]
            print(f"open {local}")
        else:
            print(f"open https://127.0.0.1:{public_port}  (this machine needs no token)")
    else:
        if args.host not in LOOPBACK and not access.in_docker():
            print(f"warning: listening on {args.host} without a token: use --lan to protect it")
        print(f"open http://127.0.0.1:{args.port}")
    if args.online:
        os.environ["LOCALHACK_WEB"] = "1"  # kit/web.py reads it; the page shows 🌐 online
        print("online: web tools on (read_url, web_search, web-agent); offline guard OFF. Models still run locally.")
    elif offline.wanted():
        offline.install(cfg.lemonade_url)
        print("offline guard: on (connections leave neither this machine nor the local network; LOCALHACK_OFFLINE=0)")
    else:
        print("offline guard: OFF (LOCALHACK_OFFLINE=0)")
    uvicorn.run(create_app(cfg, access=gate), host=args.host, port=args.port, log_level="warning", **tls)


if __name__ == "__main__":
    main()
