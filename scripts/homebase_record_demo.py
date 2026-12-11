"""Record the GAIA routing demo: run each of the 100 requests in apps/homebase/demo-all.yaml against a running kit
server and save what really happened (the agent backend, Lemonade's routing decision, the skill groups, every tool
call, the answer, the time) to apps/homebase/demo-recording.json. web/routing.html replays it.

    .venv/bin/python -m kit --app homebase          # in one terminal
    .venv/bin/python scripts/homebase_record_demo.py  # in another; 1-8 minutes per request, so run it for hours
    .venv/bin/python scripts/homebase_record_demo.py --only 7 12   # re-record prompts 7 and 12 (1-based)

Only talks to the local server (default http://127.0.0.1:8000). Each prompt is saved as soon as it finishes, so an
interrupted run keeps what it has; prompts recorded earlier and not re-run are kept.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "apps" / "homebase"
OUT = APP / "demo-recording.json"
RESULT_CHARS = 500
ANSWER_CHARS = 2000


def call(base: str, path: str, body: dict | None = None, timeout: float = 30) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def record(base: str, prompt: str, expected: list[str], groups_of: dict[str, str], timeout: float) -> dict:
    entry: dict = {"prompt": prompt, "expected": expected}
    try:
        decision = call(base, "/api/router/explain", {"prompt": prompt})
        entry["router"] = {"model": decision.get("model"), "rule": decision.get("rule")}
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        entry["router"] = {"error": str(e)}
    start = time.perf_counter()
    try:
        r = call(base, "/api/apps/homebase/run", {"input": prompt, "tools": True}, timeout)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        entry.update(ms=round((time.perf_counter() - start) * 1000), error=str(e), groups=[], steps=[], answer="")
        return entry
    steps = (r.get("data") or {}).get("steps") or []
    route = next((s for s in steps if s.get("tool") == "route"), {})
    entry.update(
        ms=round((time.perf_counter() - start) * 1000),
        model=r.get("model"),
        device=r.get("device"),
        backend=(r.get("data") or {}).get("backend") or "",  # "gaia" (AMD GAIA) or "openai" (the plain loop)
        groups=route.get("groups") or [],
        steps=[
            {
                "tool": s.get("tool"),
                "group": groups_of.get(str(s.get("tool")), ""),
                "args": s.get("args") or {},
                "result": str(s.get("result", ""))[:RESULT_CHARS],
            }
            for s in steps
            if s.get("tool") != "route"
        ],
        answer=(r.get("text") or r.get("error") or "")[:ANSWER_CHARS],
    )
    return entry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="http://127.0.0.1:8000", help="the running kit server")
    ap.add_argument("--only", type=int, nargs="*", help="1-based prompt numbers to (re-)record")
    ap.add_argument("--timeout", type=float, default=600, help="seconds per prompt")
    args = ap.parse_args(argv)

    prompts = yaml.safe_load((APP / "demo-all.yaml").read_text(encoding="utf-8"))["prompts"]
    groups_of = {t["name"]: t["group"] for t in call(args.base, "/api/homebase/tools")["tools"]}
    saved = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}
    by_prompt = {e["prompt"]: e for e in saved.get("runs", [])}
    todo = [i for i in range(1, len(prompts) + 1) if not args.only or i in args.only]
    for n in todo:
        p = prompts[n - 1]
        print(f"[{n}/{len(prompts)}] {p['prompt']}", flush=True)
        entry = record(args.base, p["prompt"], list(p["tools"]), groups_of, args.timeout)
        by_prompt[p["prompt"]] = entry
        called = [s["tool"] for s in entry["steps"]]
        print(
            f"    {entry['ms'] / 1000:.0f}s groups={entry['groups']} tools={called}"
            + (f" ERROR {entry['error']}" if entry.get("error") else ""),
            flush=True,
        )
        runs = [by_prompt[q["prompt"]] for q in prompts if q["prompt"] in by_prompt]  # in demo-all.yaml order
        OUT.write_text(
            json.dumps(
                {"recorded": datetime.now().isoformat(timespec="seconds"), "runs": runs}, indent=1, ensure_ascii=False
            )
            + "\n",
            encoding="utf-8",
        )
    used = {s["tool"] for e in by_prompt.values() for s in e.get("steps", [])}
    print(f"tools called across the recording: {len(used & set(groups_of))} of {len(groups_of)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
