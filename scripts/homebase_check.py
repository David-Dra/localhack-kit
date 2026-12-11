"""Live check of the Homebase agent against the real local model (Lemonade must be running).

Runs the demo prompts from docs/homebase-demo.md one at a time and prints, per prompt: the routed groups, the tools
called, the seconds and the start of the answer, plus a hit rate (expected group routed, expected tool called).

    .venv/bin/python scripts/homebase_check.py               # full agent runs
    .venv/bin/python scripts/homebase_check.py --route-only  # only the routing step (fast)
    .venv/bin/python scripts/homebase_check.py --markdown    # table for docs/homebase-demo.md
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kit.apps import RunRequest, load_app  # noqa: E402
from kit.capabilities import agent  # noqa: E402
from kit.config import load_config  # noqa: E402

# (prompt, expected group, expected tool)
CASES = [
    ("What needs my attention today?", "tasks", "daily_briefing"),
    ("Process my inbox", "intake", "process_inbox"),
    ("Book a dentist check-up next week in the morning", "calendar", "book_appointment"),
    ("When am I free next week for 1 hour?", "calendar", "find_free_slots"),
    ("Make a payment QR for the electricity invoice", "money", "payment_qr"),
    ("Is the mail from my bank real?", "security", "check_email"),
    ("Put my Lisbon trip in the calendar", "travel", "add_trip_to_calendar"),
    ("Which subscriptions renew soon?", "money", "find_subscriptions"),
    ("Unsubscribe me from newsletters", "email", "draft_unsubscribe"),
    ("Save Jonas's contact details from his email", "people", "contact_from_email"),
    ("When can I cancel my rental contract?", "documents", "find_deadlines"),
    ("Explain the letter from the tax office simply", "language", "explain_simply"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--route-only", action="store_true", help="only ask the router, don't run the agent")
    ap.add_argument("--markdown", action="store_true", help="print a markdown table")
    ap.add_argument("--only", type=int, nargs="*", help="case numbers to run (1-based)")
    args = ap.parse_args()

    cfg = load_config()
    app = load_app(cfg.root, "homebase")
    rows = []
    for i, (prompt, want_group, want_tool) in enumerate(CASES, 1):
        if args.only and i not in args.only:
            continue
        t0 = time.monotonic()
        if args.route_only:
            _, step = agent.route_tools(cfg, app, prompt, agent.load_tools(app.dir))
            groups, tools, answer = (step or {}).get("groups", []), [], ""
        else:
            r = agent.run(cfg, app, RunRequest(input=prompt))
            steps = r.data.get("steps", []) if isinstance(r.data, dict) else []
            groups = next((s.get("groups", []) for s in steps if s.get("tool") == "route"), [])
            tools = [s.get("tool") for s in steps if s.get("tool") not in (None, "route")]
            answer = " ".join((r.text or "").split())[:150]
        secs = time.monotonic() - t0
        g_ok = want_group in groups
        t_ok = want_tool in tools
        rows.append((i, prompt, want_group, want_tool, groups, tools, secs, answer, g_ok, t_ok))
        if not args.markdown:
            print(f"{i:2}. {prompt}")
            print(f"    groups: {', '.join(groups) or '-'} {'OK' if g_ok else 'MISS (want ' + want_group + ')'}")
            if not args.route_only:
                print(f"    tools:  {', '.join(tools) or '-'} {'OK' if t_ok else 'MISS (want ' + want_tool + ')'}")
                print(f"    {secs:.1f}s  {answer}")
            else:
                print(f"    {secs:.1f}s")
            sys.stdout.flush()

    n = len(rows) or 1
    g_hits = sum(r[8] for r in rows)
    t_hits = sum(r[9] for r in rows)
    if args.markdown:
        print("| # | Prompt | Groups | Tools | s | Answer (start) |")
        print("|---|--------|--------|-------|---|----------------|")
        for i, prompt, _wg, _wt, groups, tools, secs, answer, g_ok, t_ok in rows:
            mark = lambda ok: "✓" if ok else "✗"  # noqa: E731
            g = f"{mark(g_ok)} {', '.join(groups) or '-'}"
            t = f"{mark(t_ok)} {', '.join(tools) or '-'}"
            print(f"| {i} | `{prompt}` | {g} | {t} | {secs:.0f} | {answer.replace('|', '/')} |")
    print(f"\ngroup hit rate: {g_hits}/{len(rows)} ({100 * g_hits / n:.0f}%)", end="")
    if not args.route_only:
        print(f"   tool hit rate: {t_hits}/{len(rows)} ({100 * t_hits / n:.0f}%)")
    else:
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
