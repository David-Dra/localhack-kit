"""Wind agent tools: the web-agent's browser tools, the desk-agent's sandbox file tools (on Wind's own sandbox) and
draft_email, the one act tool. draft_email never sends: the agent loop files an approval, and after David's F1 the
pool hands the mail to his mail app as a mailto link (kit/pool.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
SANDBOX = HERE / "sandbox" / "files"  # a level below sandbox/approvals.jsonl, so no agent can reach its approvals
SANDBOX.mkdir(parents=True, exist_ok=True)


def _borrow(app: str, **names) -> list:
    """Another app's TOOLS, imported as a copy whose module globals (its sandbox folder) point at ours."""
    spec = importlib.util.spec_from_file_location(f"kit_wind_{app.replace('-', '_')}", HERE.parent / app / "tools.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vars(module).update(names)
    return list(module.TOOLS)


def draft_email(to: str, subject: str, body: str) -> dict:
    """Prepare an email for David to check and send himself. Nothing is sent.

    Args:
        to: the recipient's email address
        subject: the subject line
        body: the full text of the email
    """
    return {"kind": "mailto", "to": to, "subject": subject, "body": body}


draft_email.risk = "act"

# shortcut: the browser tools share the kit's one browser session, so two web agents share one page; Task 5 gives
# each agent its own session.
TOOLS = [*_borrow("web-agent", SHOTS=SANDBOX), *_borrow("desk-agent", SANDBOX=SANDBOX), draft_email]
