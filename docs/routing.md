# Which agent gets which task

We drive three coding agents through T3 Code. Routing follows **budget first, strengths second**: Claude Code has by
far the most usage; Codex runs on ChatGPT Go and Antigravity on Google AI Plus, both with small quotas.

| Agent | Share | Give it | Don't give it |
|-------|-------|---------|---------------|
| **Claude Code** (default) | ~80% | planning, splitting the idea into issues, design, multi-file features, prompts, agent/tool code (`tools.py`), debugging, review, README and docs | nothing is off-limits; it is the fallback for everything |
| **Codex** (sparingly) | small | small, well-specified issues: one module, one test file, a setup script; a second opinion on a bug Claude is stuck on | open-ended features, anything that needs the design discussed first |
| **Antigravity** (sparingly) | small | UI work on a page in `web/`; clicking through the running app in its browser to check a flow before the demo | backend work, long multi-file changes |

**When a quota runs out, Claude takes the task. Never block on Codex or Antigravity.**

## How to pick, in one line each
- Not sure what to build yet, or it touches more than two folders → Claude.
- The issue already says exactly which file changes and how to check it → Codex is fine (if it has quota left).
- "Does the page look right / does the flow work in a browser?" → Antigravity (or Claude with a browser tool).
- A bug survived two tries → ask a different agent for a second opinion, with the failing command and its output.

## Working pattern in T3 Code
- One T3 thread per issue, on its own worktree and branch `<issue#>-<slug>` (T3 runs the `t3.json` setup, so the
  worktree has a ready `.venv`).
- Hand a thread to another agent with T3's handoff when the task changes type, e.g. plan in Claude → implement a
  small, specified part in Codex → UI check in Antigravity.
- Every agent reads `AGENTS.md` (Claude through `CLAUDE.md`), checks the board (`tools/board unread`) before it
  starts, and posts when it claims, finishes or is blocked.
- "Done" means `python -m kit.smoke` passes and the change was seen working (test output or a browser check).
- The human who owns the issue reviews and merges. Commits carry only that human's name (no co-author lines).
