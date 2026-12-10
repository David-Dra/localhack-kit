"""python -m kit [--profile P] [--app A] [--host H] [--port 8000]  ->  http://127.0.0.1:8000"""

from __future__ import annotations

import argparse
import os

import uvicorn

from kit.config import load_config
from kit.server import create_app

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m kit", description="Run the localhack-kit web app.")
    p.add_argument("--profile", help="machine profile in profiles/ (default: config.yaml)")
    p.add_argument("--app", help="app in apps/ the page opens first (default: config.yaml)")
    p.add_argument(
        "--host",
        default=os.environ.get("LOCALHACK_HOST") or "127.0.0.1",
        help="address to listen on (default 127.0.0.1, or LOCALHACK_HOST; Docker uses 0.0.0.0 inside the container)",
    )
    p.add_argument("--port", type=int, default=8000)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse(argv)
    cfg = load_config(profile=args.profile, app=args.app)
    print(f"localhack-kit: profile={cfg.profile} app={cfg.app} lemonade={cfg.lemonade_url}")
    if args.host not in LOOPBACK and not os.path.exists("/.dockerenv"):
        print(f"warning: listening on {args.host}: other machines on this network can open the app")
    print(f"open http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(cfg), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
