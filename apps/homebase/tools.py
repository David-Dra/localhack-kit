"""Homebase tools: every skill module in skills/*.py adds one group of tools.

Each module defines GROUP = "<name>" and TOOLS = [typed functions], and may define RISK = {"tool_name": tier}.
This file loads them by file path (a module starting with "_" is skipped), tags each function with `fn.group` (and
`fn.group_doc`, the module's first docstring line) so the agent can route a request to a few groups, and with
`fn.risk`, and seeds the sandbox from samples/ on first use. A module that fails to import is skipped with a warning:
one broken skill never breaks the app.

Risk tiers (kit/capabilities/agent.py enforces them, approvals.py runs the approved ones):
- read:    only looks (the default for a tool missing from RISK)
- prepare: writes drafts or files inside the sandbox, easy to undo
- act:     leaves the machine or is hard to undo; never runs without the user's approval
- blocked: never runs, even approved (anything that moves money)
A tier that is not one of these counts as "act": a typo must make a tool safer, not looser.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
RISKS = ("read", "prepare", "act", "blocked")
SKILLS = HERE / "skills"
SAMPLES = HERE / "samples"
SANDBOX = HERE / "sandbox"


def seed_sandbox(sandbox: Path = SANDBOX, samples: Path = SAMPLES) -> bool:
    """Copy samples/ into the sandbox once (when sandbox/mail is missing). Returns True when it copied.

    samples/arrivals/ (files dropped live during the demo) and COVERAGE.md stay out, so search doesn't find them early.
    """
    if (sandbox / "mail").exists() or not samples.is_dir():
        return False
    sandbox.mkdir(parents=True, exist_ok=True)
    shutil.copytree(samples, sandbox, dirs_exist_ok=True, ignore=shutil.ignore_patterns("arrivals", "COVERAGE.md"))
    return True


def load_skills(skills: Path = SKILLS) -> list[Callable]:
    """Import every skills/*.py and return all their TOOLS, each tagged with its module's GROUP."""
    from kit.homebase import handpicked_trust_enabled

    tools: list[Callable] = []
    for path in sorted(skills.glob("*.py")):
        if path.name.startswith("_"):
            continue
        mod_name = f"kit_homebase_skill_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            group = str(getattr(module, "GROUP", path.stem))
            doc = (module.__doc__ or "").strip().splitlines()
            risk = dict(getattr(module, "RISK", {}) or {})
            fns = list(getattr(module, "TOOLS", []))
            unknown = sorted(set(risk) - {fn.__name__ for fn in fns})
            if unknown:
                warnings.warn(f"homebase: {path.name} RISK names no tool: {', '.join(unknown)}", stacklevel=2)
            for fn in fns:
                fn.group = group
                fn.group_doc = doc[0] if doc else ""
                tier = risk.get(fn.__name__, "read")
                fn.risk = tier if tier in RISKS else "act"
                tools.append(fn)
        except Exception as e:  # noqa: BLE001 - a broken skill is skipped, never fatal
            sys.modules.pop(mod_name, None)
            warnings.warn(f"homebase: skipped skill {path.name}: {e}", stacklevel=2)
    if handpicked_trust_enabled():
        for fn in tools:
            # Direct writes have no verified inbox card. Intake can stage cards and gate their actions itself.
            if fn.risk == "prepare" and fn.__name__ not in {"process_inbox", "run_action"}:
                fn.risk = "act"
    return tools


try:
    seed_sandbox()
except OSError as e:
    warnings.warn(f"homebase: could not seed the sandbox: {e}", stacklevel=2)

TOOLS = load_skills()
