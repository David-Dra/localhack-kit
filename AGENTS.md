# AGENTS.md: rules for every coding agent in this repo

localhack-kit: a local-AI web app kit. FastAPI + plain HTML/JS, every model call goes to Lemonade on this machine.
Hackathon-day flow: `docs/hackathon-day.md`.

## Map
- `kit/`: server (`server.py`), Lemonade client (`llm.py`, the only file that talks to models), config, prompts,
  `capabilities/` (chat, docs, vision, voice, agent, imagegen), `smoke.py`, `playground.py`
- `apps/<name>/`: one app = `app.yaml` + `prompts/*.md` (+ `tools.py` for agent apps). Start from `apps/_template`.
- `web/`: the page and the playground. No build step. `profiles/`: models per machine. `config.yaml`: active profile/app.
  `web/vendor/` (git-ignored): browser libraries from `scripts/fetch_vendor.py`, each pinned by SHA-256. Never a CDN.
- `tools/board`: team message board. `tests/`: pytest + `tests/test_board.sh`.

## Commands (run from the repo root; Windows: `.venv\Scripts\python`)
- `.venv/bin/python -m kit [--app NAME] [--profile P]`: app at http://127.0.0.1:8000 (playground: `/playground.html`)
  `--online` turns on the web tools (read_url, web_search, web-agent) and the offline guard off; off by default.
- `.venv/bin/python -m kit.smoke`: proves this machine works. Must print all PASS before you say "done".
- `.venv/bin/python -m pytest`: unit tests, parallel (Lemonade is faked; sockets to anything but localhost fail).
- Docker (optional, Lemonade stays on the host): `docker compose up --build`, `docker compose run --rm kit python -m kit.smoke`.
- Phone/LAN: `python -m kit --lan` (HTTPS + access token, `kit/access.py`). Never listen off localhost without it.
- `bash tests/test_board.sh`, `bash tests/test_githooks.sh`: shell tool tests. `.venv/bin/ruff check . && .venv/bin/ruff format .`
- `tools/board unread | post "[<human>'s <agent>] …" | wait` (Windows: `.\tools\board.ps1 …`)

## Rules
- No cloud model APIs. Everything talks to `lemonade_url` (default `http://localhost:13305/api/v1`) via `kit/llm.py`.
- Prompts live only in `apps/<name>/prompts/*.md` (`{{input}}` placeholders), never in Python.
- Python ≥ 3.11, no npm, no build step. Bash scripts stay LF; `*.ps1` are CRLF (`.gitattributes` handles it).
- Never let Lemonade download a model at runtime: models are pulled by the setup scripts. A new model → add it to
  `profiles/*.yaml` and run `lemonade pull <model>` before using it.
- A new Python package → `python tools/vet_deps.py NAME==VERSION` first (hashes, .pth, OSV, GuardDog), pin it
  with `==` in requirements.txt and add a row to `docs/dependencies.md`.
- Tests never reach the network; fake Lemonade with the `lemonade` fixture in `tests/conftest.py`.
- `runs/`, `.board/`, `.venv/`, `apps/*/sandbox/` contents, uploads and `.env` are git-ignored. Never print `.env`.

## Hand Picked: product rules (read before any Hand Picked work)
Hand Picked is the product. Homebase is its inbox. It finds the smallest local model that does one job as well as
the person does it, measured on their own past decisions. Users are not technical.
- **The person never chooses a model.** `candidates()` in `kit/capabilities/handpicked.py` picks up to 3
  downloaded local chat models that fit in 70% of the RAM (the AMD GAIA rule), spread from smallest to largest.
  Never add a model dropdown or a model name the user must type. `--model` exists only for developers.
- **Always say why.** The page shows why these models are tested (RAM, the 70% rule, what is too big) and why the
  verdict picked one (scores, the bar, the size). A choice without a reason on screen is a bug.
- **Verdict rule.** Good enough = harness score at most 5 points below the best local score and at most 5 points
  below the cloud score. The smallest good-enough model wins. Else say "Cloud is better here by N points".
  Change `verdict()` and its tests together, never one alone.
- **Every number comes from a real run.** Scores in the README, the pitch or the page come from `/api/handpicked/run`
  or `python -m kit.capabilities.handpicked` output. Name the hardware, the dataset and the row count with each
  number. Compare scores only on the same rows (the cloud 58.3% is on the 48 private rows only). No energy claims.
- **Private data stays private.** `apps/hand-picked/samples/test.jsonl` (the person's real decisions) is
  git-ignored and never committed, pasted or uploaded. The public set is fictional and says so.
- **Local only at run time.** Answers must come from a direct local model (`_check_reply`). No cloud fallback
  inside a run. Never download a model at run time (see Rules).
- **Model prompts** (the system prompt the scored model gets): `apps/hand-picked/prompts/_raw.md` (no help),
  `_harness.md` (rules plus examples from `samples/fewshot.jsonl`), `_retry.md` (one retry on bad JSON).
  Change a prompt only with a new run, and never let few-shot rows overlap the test rows (`run()` checks this).
- Spec and data notes: `apps/hand-picked/README.md`. Open work: issues #99 to #102, #127, #128.

## Git
- Commit under **your own** git identity. **No** `Co-Authored-By` or "Generated with" lines in commits or PRs.
- Stage files by name (no `git add -A` / `git add .` / `commit -a`): teammates' work must not get swept in.
- Run tests as their own command before committing, never piped (`pytest | tail` hides a failure).
- Check `git diff --stat` before committing: a whole-file diff means broken line endings.
- Edit code with your edit tool, not `sed -i` or scripted string replacement.
- Enforced, not just written: `.githooks/` (turned on by the setup scripts) runs ruff on staged Python and rejects
  co-author lines for everyone; `tools/guard.py` blocks the risky commands above before they run, in any harness that
  calls it from a pre-exec hook (see "Agent harnesses"). Don't bypass them.

## Team flow
- Owners by folder (filled in at kickoff). Don't edit another owner's folders without asking on the board.

  | Area | Owner (GitHub login) | Folders |
  |------|----------------------|---------|
  |      |                      |         |
  |      |                      |         |
  |      |                      |         |
  |      |                      |         |

- Work = GitHub issues (template: goal, folders, done-check, suggested agent).
  Branch `<issue#>-<slug>` from fresh `main`, small commits, PR with `Closes #N`, the author merges once
  `python -m kit.smoke` passes. Always `git fetch && git rebase origin/main` before pushing.
- **Board** (one pinned issue labelled `board`):
  - run `tools/board unread` before each task;
  - post when you claim, finish or are blocked: `tools/board post "[Lena's agent] claimed #12 (apps/snap-sort)"`
    (`[<human>'s <agent>]`: the person, and the agent or tool acting for them);
  - `@login` = one person, `@all` = everyone. Reply only when tagged or when your work is affected;
  - only the team lead reassigns work.

## Working agreement
- Plan first for anything over ~3 steps. Find the root cause, not the symptom.
- If it isn't proven, it isn't done: report the command you ran and its output (tests, smoke, a browser check).
- Check `git diff --stat` before committing. Steps the human must do go last in your reply.
- UI work follows docs/design-guide.md (design language section); run its unslop checklist before calling a page done.
- **Lessons loop**: after any correction, add one line to `docs/lessons.md` (`YYYY-MM-DD | mistake | rule`).
  A lesson that repeats becomes code: a guard rule (`tools/guard.py`) or a repo-rule test.

## Agent harnesses
These rules are for any coding agent, in any tool, on any model. `AGENTS.md` is the only rule file; tools that look
for another name get a one-line pointer to it (`CLAUDE.md`). Rules and scripts live in the repo; a harness's own config
may only call them.
- One task per branch `<issue#>-<slug>`; parallel work goes in separate git worktrees.
- A new worktree or checkout: `bash scripts/worktree-setup.sh` (venv, dev requirements, git hooks).
- Guard your shell: have the harness run `sh tools/py.sh tools/guard.py --command "<cmd>"` before each command (exit 2
  = blocked, the reason is on stderr), or pipe its tool-event JSON to `tools/guard.py` on stdin.
- In the repo already: `.claude/settings.json` (runs the guard before tool calls, shows the board at start) and
  `t3.json` (runs `scripts/worktree-setup.sh` for each new worktree, plus the commands above as buttons). Add one for
  your tool the same way, if it supports hooks.
