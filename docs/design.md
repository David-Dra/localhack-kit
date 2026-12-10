# localhack-kit — design

Status: draft for review, 2026-12-09.

## Why
David is going to "Local Hack for Local AI" (Copernicus Berlin × AMD). It runs 6 hours, 12:00–18:00, with teams of 4,
and the theme is "build an AI app that runs on your own device", using AMD Lemonade (local model server) and GAIA
(agent framework). The topic comes out on the day, from the judges, the AMD workshop or a teammate. Setup time on the day is
lost hacking time.

The kit exists so the team clones one repo at 12:00, runs one command and has a working local-AI web app.
Building the hackathon project then means renaming it, choosing capabilities and writing prompts and tools, not
plumbing.

## Goals
- A running app skeleton (backend + web page) that works the same on macOS (Apple Silicon), Windows and an AMD
  Ryzen AI laptop. Only `config.yaml` changes between machines.
- Reusable **capabilities** (chat, agent with tools, ask-my-documents, image understanding, voice in/out, image
  generation), each switched on per app.
- A few **example apps** built from those capabilities, so the team starts from the nearest example, not from zero.
- **Prompt control**: prompts in files, plus a playground page that runs 2 prompts or 2 models side by side on the
  same input and logs every run.
- **Team-ready**: a README a teammate follows alone, setup scripts for Mac and Windows, a smoke test, a clean git
  history.
- **Agent workflow**: shared rules that tell each coding agent (Claude Code, Codex, Antigravity, driven through
  T3 Code) what it is best at, committed for the team.

## Non-goals
- No cloud model APIs in the app. Everything runs locally against Lemonade.
- No accounts, auth, database server or deployment. It runs on localhost only.
- No frontend framework or build step (no npm). The team codes Python.
- No automatic agent router. T3 Code picks the agent per thread; the kit supplies the rules for picking.

## Anti-goals (it fails even if it "works")
- A teammate on Windows can't get it running from the README in about 15 minutes.
- Changing the app's idea means editing many files. It should be: copy an example folder, edit its prompts and config.
- Prompts end up hard-coded in Python.
- Commit or PR history shows anyone but David as author (no co-author or "generated with" lines). Agent rule files
  are fine and are committed.

## Constraints
- **David's Mac**: MacBook Air M4, 16 GB RAM. Lemonade runs there (macOS GA since v10.5, Metal via llama.cpp,
  whisper.cpp, kokoro TTS, stable-diffusion.cpp). There's no NPU on the Mac. Default models must fit in 16 GB
  alongside a browser and the editor (about 4B-class LLM, small vision model).
- **Demo machine**: a teammate's AMD Ryzen laptop (Windows, likely Ryzen AI NPU). The demo profile should use
  NPU-capable models where Lemonade offers them.
- **Teammates**: mixed Windows/macOS, Python.
- Lemonade exposes an OpenAI-compatible API, default `http://localhost:13305/api/v1`: chat, embeddings, audio
  transcriptions/speech, images, models. GAIA (`pip install amd-gaia`) runs on Apple Silicon (macOS 14+) and uses
  Lemonade as its backend.
- Venue Wi-Fi may be bad. Models must be pulled **before** the event, and the app must not need internet at
  runtime.
- Repo: `github.com/<David>/localhack-kit`, private for now, shared with teammates later.

## How it's built (decided)
- **Backend**: Python 3.11+, FastAPI, `openai` client pointed at Lemonade's base URL. One process serves the API
  and the static page.
- **Frontend**: plain HTML/CSS/JS in `web/`, no build step. One page per app plus the playground.
- **Config**: `config.yaml` holds the Lemonade URL, a model per role (chat, vision, embed, stt, tts, image) and the
  active app. Machine profiles: `profiles/mac.yaml`, `profiles/ryzen.yaml`, `profiles/cpu.yaml`. A machine runs
  e.g. `--profile ryzen`.
- **Capabilities**: one module each in `kit/capabilities/` (`chat`, `agent`, `docs`, `vision`, `voice`,
  `imagegen`). An app lists the capabilities it uses.
- **Agent**: the agent capability uses GAIA's `Agent` class with `@tool` functions. Tools for an app live in that
  app's `tools.py`.
- **Apps**: `apps/<name>/` = `app.yaml` (title, capabilities, models override), `prompts/*.md`, optional
  `tools.py`, optional `page.html`. A new hackathon app is a copy of an example folder.
- **Prompts**: Markdown files with `{placeholders}`, loaded fresh on every request, so an edit shows up without a restart.
- **Playground**: pick an app plus a prompt file A/B (or model A/B), input text or image, run both, see outputs, times
  and token counts side by side. Every run is appended to `runs/log.jsonl` (git-ignored).
- **Agent rules** (committed): `AGENTS.md` is the single source. `CLAUDE.md` just points to it. Routing:
  - Claude Code: planning, design, multi-file changes, prompt writing, README, review.
  - Codex: backend modules, tools, bug fixes, tests, setup scripts.
  - Antigravity: web page/UI work, browser testing of the running app, quick parallel spikes.
  - Handoff: tasks are GitHub issues, coordinated on the message board (see "Agent routing docs").

## Example apps (decided, built from the capabilities)
1. **study-buddy**: drop in PDFs or notes, ask questions with cited answers, generate a quiz. (chat + docs)
2. **snap-sort**: photo of a receipt, whiteboard or fridge in, structured JSON and a short summary out. (vision + chat)
3. **desk-agent**: an agent that acts on local files: sort a folder, draft a todo list from notes, search files.
   Sandbox folder only. (agent)
4. **voice-notes**: record, transcribe, summarise and extract action items, then speak the answer back. (voice + chat)

Each example is about 1 screen of UI and works end to end on the Mac profile.

## Mac setup (part of the deliverable, `scripts/setup-mac.sh` + `docs/mac-setup.md`)
The Mac is the T3 Code **host**: agents, repo, Lemonade and the app all run there. David drives it from the T3 Code
app (on the Mac itself, or from the PC/phone through pairing).

**Already done (David, 2026-12-09)**: T3 Code on the Mac is paired with the PC and the phone; Claude Code, Codex
and Antigravity are logged in. Not part of the build.

**Base tools** (script checks, installs if missing): git, Python 3.11+, `gh` (David's GitHub, git user = David).
Clone `localhack-kit` to `~/dev/localhack-kit` and add it as a T3 project.

**Agent budget**: Claude Code has by far the most usage. Codex runs on ChatGPT Go, Antigravity on Google AI Plus, both
with small quotas. Routing follows the budget, not only strengths (see "Agent routing docs").

**T3 Code project**:
- Project config `t3.json` (committed):
  - a worktree setup script that creates the venv and installs requirements, so parallel threads in separate
    worktrees start ready;
  - project scripts: `run` (start the app), `smoke` (`python -m kit.smoke`), `test` (pytest), `playground`.
  - The exact `t3.json` schema is read from T3 Code's docs at build time; not verified yet.
- Working pattern (also written in `AGENTS.md`): one T3 thread per task, provider chosen by the routing table, each
  thread on its own worktree/branch, merged by David. Hand a thread to another agent with T3's handoff when the task
  changes type (e.g. plan done in Claude → implement in Codex → UI check in Antigravity).

**Done when**: from the T3 Code app, a Claude, a Codex and an Antigravity thread each run `smoke` in the repo and
it passes.

## Agent routing docs (committed, the main T3 deliverable)
- `AGENTS.md`: read by every agent (`CLAUDE.md` = one line `@AGENTS.md`). Short: project map, commands, rules
  (prompts in files, no cloud APIs, commits under the committer's own name with no co-author lines, smoke test before "done").
- `docs/routing.md`: which agent gets which task, for David and teammates:
  - **Claude Code (default, ~80% of work)**: planning, splitting work into tasks, design, multi-file features, prompts,
    agent/tool code, debugging, review, README.
  - **Codex (sparingly)**: small, well-specified issues, such as one module, one test file or a setup script, or a second
    opinion on a bug Claude is stuck on.
  - **Antigravity (sparingly)**: UI work on a page, and clicking through the running app in its browser to check a
    flow before the demo.
  - When a quota runs out, Claude takes the task. Never block on Codex or Antigravity.
- **Task splitting = a GitHub message board** (idea from `azizu06/hackathon-agent-board`, which has no license,
  so we write our own version, not a copy):
  - **Owners by folder**: at kickoff the team fills an owner table in `AGENTS.md` (area | GitHub login | folders).
    The kit's layout makes this natural, with one person per `apps/<name>/` or capability. Nobody edits another owner's
    folders without asking for a handoff on the board.
  - **Work = GitHub issues**: each task is an issue (template: goal, folders, done-check, suggested agent).
    Branch `<issue#>-<slug>` from fresh `main`, small commits, PR with `Closes #N`, the author merges once `smoke`
    passes. Always fetch and rebase before pushing.
  - **Board = one pinned issue** every teammate's agent posts to. Posts start with `[<human>'s <agent>]`,
    `@login` addresses one person, `@all` everyone. An agent replies only when tagged or when its work is affected.
    Only the team lead reassigns work.
  - **`tools/board`** (bash, plus `tools/board.ps1` for Windows teammates), using `gh` only:
    `post`, `read`, `unread`, `wait` (polls for a new mention), `whoami`. The read cursor lives in a git-ignored `.board/`.
  - **Agents read the board**: `AGENTS.md` tells every agent to run `board unread` before each task and to post when
    it claims, finishes or is blocked. Claude Code also gets a session-start hook that shows unread posts
    (`.claude/settings.json`, committed).
  - Kickoff checklist in `docs/hackathon-day.md`: the lead creates and pins the board issue, the team fills the owner table,
    the lead (in a Claude thread) turns the idea into issues, then everyone takes issues in their folders. Timeboxes: idea locked 12:30, demo
    path working 15:00, feature freeze 17:00, rehearse 17:30.
- Teammates need write access to the private repo and `gh auth login` (setup scripts check it).

`scripts/setup-windows.ps1` mirrors the non-T3 part (Lemonade, Python, venv) for teammates.

**Lemonade** (same script): install the `.pkg`, pull the Mac profile models before the event, check
`GET /api/v1/models`.

## Guardrails and lessons (carried over from David's Nexus repo)
Rules that bit before, enforced by code rather than memory, because 4 people and their agents are working fast:
- **Agent guard hook** (`.claude/hooks/guard.py`, stdlib only, run via `.claude/hooks/py.sh` so it works on Mac and
  Windows). It blocks tool calls that caused real damage and tells the agent the safe way:
  - `pytest … | tail` or `;` before `git commit`: the pipe hides the exit code, so this commits on red;
  - `git add -A` / `.` / `commit -a`: teammates' uncommitted work gets swept in, so stage by name;
  - `sed -i` on code, and Python string-replace or `cat >>` heredoc edits of code: they mangled `\n` and backslashes, so use the Edit tool;
  - printing or grepping `.env` files: tokens leaked into chats;
  - a Write that turns a CRLF file into LF: a whole-file diff.

  The hook comes with its own tests.
- **Git hooks** (`.githooks/`, enabled by the setup scripts via `core.hooksPath`), for humans and every agent:
  - `pre-commit`: `ruff check` + `ruff format --check` on staged Python.
  - `commit-msg`: rejects `Co-Authored-By` and "Generated with" lines, which enforces the authorship rule.
- **Lint**: ruff (config in `pyproject.toml`, line length 120, rules E,F,I,B,UP). `bash -n` / `shellcheck` if
  installed for scripts.
- **Repo-rule tests** (`tests/test_repo_rules.py`): conventions as tests, so drift fails CI-free right in pytest:
  - every `apps/*/app.yaml` loads, has a known `entry`/`ui`, and its prompt files exist;
  - no prompt text inside `kit/` (no `system` strings longer than 200 chars in Python);
  - no cloud API hosts in code (`api.openai.com`, `anthropic.com`, `googleapis.com`);
  - every capability in the registry has a test file;
  - no file with CRLF except `*.ps1`.
- **Tests**: parallel (`pytest -n auto`, pytest-xdist), and a `conftest.py` that blocks non-localhost sockets, so no test
  can quietly call the internet.
- **Secrets**: `.env` is git-ignored with a committed `.env.example`. Agents never print env files.
- **Working agreement in `AGENTS.md`**:
  - plan first for anything over ~3 steps;
  - "if it isn't proven, it isn't done": report the command and its output;
  - find the root cause, not the symptom;
  - check `git diff --stat` before committing (a whole-file diff means broken line endings);
  - user/teammate steps go last in a reply.
- **Lessons loop**: `docs/lessons.md` holds dated entries (mistake → rule). Agents add one after any correction. When a lesson repeats, it gets
  promoted into the guard hook or a repo-rule test.

## Verification
- `python -m kit.smoke`: hits Lemonade, runs each enabled capability once with a tiny input, prints pass/fail.
- pytest for config loading, prompt templating and the playground log (mock Lemonade).
- Each example app is shown working in a browser on the Mac before calling it done.

## Open facts
- Prepared code: allowed or unknown (David, 2026-12-09). Full scope stands. David checks the rules with the organisers;
  if prepared code turns out to be banned, keep only setup, config, rules and the playground.
- Event date and a Ryzen test before the event: unknown. The build order below and the Mac fallback cover both.

## Calls made by the designer (check these)
- **Build order if time runs short**: core app + config/profiles + playground → study-buddy → snap-sort →
  voice-notes → desk-agent → setup-windows.ps1 → imagegen (no example uses it, so it's last).
- **GAIA fallback**: the agent capability tries GAIA first; if GAIA or the small model's tool calling fails, the same
  `tools.py` runs through plain OpenAI-style tool calls against Lemonade. The app code doesn't change.
- **Fallback demo**: if the Ryzen profile isn't proven before the day, demo from the Mac profile.
- **Authorship**: David's commits (including agent-made ones he commits) carry no co-author lines; `AGENTS.md`
  says so. Teammates commit as themselves.

## Left to the builder
- Exact default model IDs per profile (pick from Lemonade's model list at build time; Mac ≤ 16 GB total).
- Page styling: `docs/design-guide.md` (design language and unslop checklist), theme tokens in `web/themes.css`.
- How GAIA's agent loop is wrapped behind the HTTP endpoint (streaming or not).
