"""python -m kit [--profile P] [--app A] [--port 8000]  ->  http://127.0.0.1:8000"""

from __future__ import annotations

import argparse

import uvicorn

from kit.config import load_config
from kit.server import create_app


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kit", description="Run the localhack-kit web app.")
    p.add_argument("--profile", help="machine profile in profiles/ (default: config.yaml)")
    p.add_argument("--app", help="app in apps/ the page opens first (default: config.yaml)")
    p.add_argument("--port", type=int, default=8000)
    args = p.parse_args(argv)

    cfg = load_config(profile=args.profile, app=args.app)
    print(f"localhack-kit: profile={cfg.profile} app={cfg.app} lemonade={cfg.lemonade_url}")
    print(f"open http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(cfg), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
