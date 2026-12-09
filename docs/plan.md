# localhack-kit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A team-ready, local-only AI app kit (FastAPI and a plain web page on Lemonade) with 6 capabilities, 4 example
apps, a prompt playground, a GitHub-issue message board for task splitting, and shared agent routing docs.

**Architecture:** One Python package `kit/`. It holds the config and profiles, a Lemonade client, prompt files, a
capability registry and a FastAPI server. It serves `web/`. Each example app is a folder `apps/<name>/` (app.yaml,
prompts, optional tools). Every model call goes through Lemonade's OpenAI-compatible API, so a machine switch is
only a profile switch.

**Tech Stack:** Python 3.11+, FastAPI, uvicorn, openai, httpx, PyYAML, numpy, pypdf, python-multipart, amd-gaia
(optional import), pytest. Plain HTML/CSS/JS. bash and PowerShell scripts, `gh` CLI.

**Spec:** `docs/design.md`

**Where this runs:** on David's MacBook Air M4 (`~/dev/localhack-kit`), in a T3 Code thread with Claude Code. Lemonade
is installed there in Task 1, so live checks run against the real server.

## Global Constraints
- Python ≥ 3.11. No npm and no build step. No cloud model APIs at runtime. Everything talks to `lemonade_url` (default
  `http://localhost:13305/api/v1`).
- Prompts live only in `apps/<name>/prompts/*.md`, never in Python.
- Commits under the committer's own git identity, with **no** `Co-Authored-By` or "Generated with" lines, in commits or PRs.
  The repo's `.claude/settings.json` sets `"includeCoAuthoredBy": false` (check the current setting name in
  Claude Code's settings docs and use whatever replaced it).
- Mac profile default models must fit a 16 GB machine running a browser and an editor (about 4B-class LLM).
- `.gitattributes`: `* text=auto eol=lf`, `*.ps1 text eol=crlf`. Bash scripts must stay LF.
- Tests never reach the network. Lemonade is faked with `httpx.MockTransport`.
- Guardrails (guard hook, git hooks, ruff, repo-rule tests) come in Task 12. Until then, follow them by hand: run tests as
  their own command before committing, stage files by name, edit code with the Edit tool, never `sed -i`.
- `runs/`, `.board/`, `.venv/`, `apps/*/sandbox/` contents and uploaded docs are git-ignored.

## Review Focus
1. **Lemonade down or model not pulled**: the API returns HTTP 503 with a readable message naming the model and the
   fix (`lemonade pull <model>`), the page shows it, and smoke prints FAIL with the same text. No stack traces. → Task 2, Task 3.
2. **Prompts containing JSON braces** (`{"total": 0}` examples) render unchanged, and only `{{name}}` is substituted. → Task 2.
3. **Desk-agent path escape** (`../`, absolute paths, symlinks out of the sandbox): refused with an error the model
   sees, with no file touched outside the sandbox. → Task 8.
4. **Small model returns fenced or invalid JSON** (snap-sort): ```` ```json ```` fences are stripped, and on failure the reply comes back
   raw with `"parse_error": true` instead of a 500. → Task 6.
5. **PDF with no extractable text or a huge document**: a scanned PDF gives "no text found in <file>", and docs are capped
   (default 400 chunks per session) with a message when the cap is hit. → Task 5.

---

## File map
```
.gitattributes .gitignore requirements.txt config.yaml README.md AGENTS.md CLAUDE.md t3.json
profiles/{mac,ryzen,cpu}.yaml
kit/{__init__,__main__,config,llm,prompts,apps,server,playground,smoke}.py
kit/capabilities/{__init__,chat,docs,vision,voice,agent,imagegen}.py
apps/{study-buddy,snap-sort,desk-agent,voice-notes}/{app.yaml,prompts/*.md}  (+ desk-agent/tools.py)
web/{index.html,playground.html,app.js,playground.js,style.css}
tools/{board,board.ps1}  .claude/settings.json  .github/ISSUE_TEMPLATE/{task.md,board.md}
scripts/{setup-mac.sh,setup-windows.ps1}
docs/{design.md,plan.md,routing.md,hackathon-day.md,mac-setup.md}
tests/{conftest.py,test_config.py,test_llm.py,test_prompts.py,test_server.py,test_playground.py,
       test_docs.py,test_vision.py,test_voice.py,test_agent.py,test_imagegen.py,test_board.sh}
```

---

### Task 1: Repo, Mac setup script, config loader

**Files:** Create `.gitattributes`, `.gitignore`, `requirements.txt`, `config.yaml`, `profiles/*.yaml`, `kit/__init__.py`,
`kit/config.py`, `scripts/setup-mac.sh`, `docs/mac-setup.md`, `tests/conftest.py`, `tests/test_config.py`.

**Interfaces:**
- Produces: `@dataclass Config(root: Path, profile: str, app: str, lemonade_url: str, models: dict[str, str])` with
  model roles `chat, vision, embed, stt, tts, image`. `load_config(profile: str | None = None, app: str | None = None,
  root: Path = ROOT) -> Config`. Priority: argument > env `LOCALHACK_PROFILE` / `LOCALHACK_APP` > `config.yaml`.
- `ROOT = Path(__file__).resolve().parent.parent`.

- [ ] **Step 1:** The repo already exists (`gh repo clone David-Dra/localhack-kit ~/dev/localhack-kit`, branch `main`, holding only `docs/`). Write `.gitattributes` and `.gitignore` per Global Constraints, plus `requirements.txt`
  (amd-gaia in a separate optional line, commented `# optional: agent backend`). Run `git config user.name` and check it's David's.
- [ ] **Step 2: tests** `test_load_default` (config.yaml `profile: mac, app: study-buddy` → `cfg.models["chat"]` from
  `profiles/mac.yaml`), `test_env_overrides_file`, `test_arg_overrides_env`, `test_unknown_profile_raises` (`ValueError`
  whose message lists the available profiles). Use a `tmp_path` root fixture in `conftest.py`.
- [ ] **Step 3:** Run `pytest tests/test_config.py -q`. Expected: FAIL (import error).
- [ ] **Step 4:** Implement `kit/config.py`. Profiles hold `lemonade_url` and `models`. Fill in the model IDs like this:
  - **mac:** start Lemonade (Step 6) and choose from `GET /api/v1/models` plus Lemonade's model list docs. Pick a ≤4B instruct
    LLM with tool calling, a small vision model, an embedding model, Whisper small/base, kokoro and an SD-turbo-class
    image model.
  - **ryzen:** use the NPU/hybrid variants Lemonade lists for Ryzen AI, with a comment `# verify on the Ryzen laptop`.
  - **cpu:** small GGUF models.
- [ ] **Step 5:** Run `pytest tests/test_config.py -q`. Expected: 4 passed.
- [ ] **Step 6:** Write `scripts/setup-mac.sh` (`set -euo pipefail`, idempotent). It:
  - checks for brew, git, `python3 ≥ 3.11` and `gh auth status`;
  - installs Lemonade from the latest release `.pkg` if `lemonade` is missing, after asking y/N;
  - creates `.venv` and runs `pip install -r requirements.txt`;
  - runs `lemonade pull` for each model in `profiles/mac.yaml`;
  - checks `curl -fsS $URL/models`;
  - prints `zsh -lc 'command -v claude codex agy'`.

  `docs/mac-setup.md` says what the script does and that T3 pairing and agent logins are already done. Run it on the Mac.
  Expected: it ends with "setup ok" and lists the models.
- [ ] **Step 7:** Commit `feat: repo skeleton, profiles, config loader, mac setup`.

### Task 2: Lemonade client and prompt files

**Files:** Create `kit/llm.py`, `kit/prompts.py`, `tests/test_llm.py`, `tests/test_prompts.py`.

**Interfaces:**
- Consumes: `Config`.
- Produces:
  - `@dataclass Result(text: str, ms: int, model: str, tokens: int | None = None, data: dict = field(default_factory=dict))`.
  - `class LemonadeError(Exception)` with `.status: int = 503` and a readable message.
  - `client(cfg) -> openai.OpenAI`. It uses the module global `http_client: httpx.Client | None = None`, which tests set.
  - `chat(cfg, messages: list[dict], role: str = "chat", model: str | None = None, **kw) -> Result`.
  - `prompts.render(app_dir: Path, name: str, **vars) -> str`.

- [ ] **Step 1: tests**
  - `test_chat_returns_text_and_tokens`: a MockTransport returns a chat completion, so `r.text == "hi"` and `r.tokens == 5`.
  - `test_connection_refused_raises_lemonade_error`: the message contains "Lemonade" and the url.
  - `test_model_not_found_message`: a 404 gives a message that contains `lemonade pull <model>`.
  - `test_render_substitutes_double_braces`.
  - `test_render_keeps_json_braces`: `'{"a": 1} {{x}}'` with `x=2` gives `'{"a": 1} 2'`.
  - `test_render_missing_var_raises`: a `KeyError` naming the variable.
  - `test_render_reads_file_fresh`: edit the file between two calls and check the second call returns the new text.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. `render` uses the regex `\{\{(\w+)\}\}` on `app_dir/"prompts"/f"{name}.md"`, read on every call.
- [ ] **Step 4:** Run them. Expected: all pass.
- [ ] **Step 5:** Commit `feat: lemonade client and prompt files`.

### Task 3: Apps, chat capability, server, main page, smoke

**Files:**
- Create: `kit/apps.py`, `kit/capabilities/__init__.py`, `kit/capabilities/chat.py`, `kit/server.py`, `kit/__main__.py`, `kit/smoke.py`, `web/index.html`, `web/app.js`, `web/style.css`, and one minimal app `apps/study-buddy/app.yaml` + `prompts/system.md` (chat only for now).
- Test: `tests/test_server.py`.

**Interfaces:**
- `@dataclass AppSpec(name, title, description, entry: str, ui: str, dir: Path, prompts: list[str], models: dict[str, str])`.
  - `entry` is one of `chat|docs|vision|voice|agent|imagegen`.
  - `ui` is one of `text|image|audio|docs`.
  - `prompts` comes from the `prompts/*.md` names.
- `list_apps(root) -> list[AppSpec]` and `load_app(root, name) -> AppSpec`. Folders starting with `_` are skipped.
- `@dataclass RunRequest(input: str = "", prompt: str = "system", model: str | None = None, image: str | None = None, session: str = "default")`. `image` is a data URL.
- `capabilities.CAPABILITIES: dict[str, Callable[[Config, AppSpec, RunRequest], Result]]`. `capabilities.run(cfg, app, req)` applies the app's `models` overrides on top of the profile.
- `chat.run`: messages are `[system: render(prompt, input=req.input), user: req.input]` with role `chat`.
- `server.create_app(cfg) -> FastAPI`:
  - `GET /api/health` returns `{lemonade: bool, url, models_missing: [..]}`.
  - `GET /api/apps` lists the apps; `GET /api/apps/{name}` returns one app.
  - `POST /api/apps/{name}/run` takes a RunRequest JSON and returns `{text, ms, model, tokens, data}`.
  - `GET /` serves `web/`.
  - `LemonadeError` maps to a 503 `{error}`.
- `python -m kit [--profile P] [--app A] [--port 8000]` starts uvicorn on 127.0.0.1.
- `python -m kit.smoke [--profile P]`:
  - prints `PASS/FAIL <check>`;
  - checks: Lemonade reachable, each role's model present, one chat call, one embedding call;
  - exits 1 on any FAIL.

- [ ] **Step 1: tests** (FastAPI TestClient, Lemonade mocked):
  - `test_list_apps_skips_underscore`;
  - `test_run_chat_returns_text`;
  - `test_lemonade_down_gives_503_with_message`;
  - `test_unknown_app_404`;
  - `test_unknown_prompt_404`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement the backend.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Build the page: an app picker, a prompt-file picker, an input matching `ui`, output with ms/tokens and a health banner when Lemonade is down. Keep it clean, readable on a projector, with dark and light.
- [ ] **Step 6:** Live check on the Mac:
  - `python -m kit.smoke` gives all PASS;
  - `python -m kit`, then open http://127.0.0.1:8000 and send one chat message in study-buddy, which gets an answer;
  - stop Lemonade, and the banner shows the readable error.
- [ ] **Step 7:** Commit `feat: app registry, chat capability, server, page, smoke`.

### Task 4: Playground

**Files:** Create `kit/playground.py`, `web/playground.html`, `web/playground.js`, `tests/test_playground.py`.

**Interfaces:**
- `@dataclass Variant(prompt: str = "system", model: str | None = None)`.
- `run_pair(cfg, app: AppSpec, req: RunRequest, a: Variant, b: Variant, log_path: Path) -> dict`.
  - It returns `{"a": Result-as-dict, "b": ...}`.
  - It runs sequentially, and an error in one side is returned as `{"error": msg}` for that side only.
  - It appends one JSON line per run: `{ts, app, input, image: bool, a: {prompt, model, text, ms, tokens}, b: {...}}`.
- `POST /api/playground` takes `{app, input, image?, a, b}`, and `GET /api/playground/log?limit=50` returns the newest entries first.

- [ ] **Step 1: tests**
  - `test_pair_runs_both_and_logs_one_line`;
  - `test_one_side_error_keeps_other`;
  - `test_log_endpoint_newest_first`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement the backend.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Build the page: two columns (prompt file and model dropdowns from the profile and `/models`), one shared input, an optional image, and a "Run both" button. Below it, a log list where clicking an entry refills the form.
- [ ] **Step 6:** Live check: compare 2 prompts on study-buddy. Both answers show, and `runs/log.jsonl` grows by 1.
- [ ] **Step 7:** Commit `feat: prompt playground`.

### Task 5: study-buddy (docs capability)

**Files:** Create `kit/capabilities/docs.py`, `apps/study-buddy/prompts/{system,quiz}.md`, `tests/test_docs.py`. Modify `apps/study-buddy/app.yaml` (`entry: docs`, `ui: docs`) and `kit/server.py`.

**Interfaces:**
- `add_document(cfg, app, session: str, filename: str, data: bytes) -> int` returns the number of chunks added.
  - It accepts `.pdf` (pypdf), `.md` and `.txt`.
  - Chunks are about 800 chars with 100 overlap.
  - Chunks are embedded via role `embed`.
  - The store is in memory, `dict[(app, session)] -> list[Chunk]`. `shortcut: in-memory, lost on restart; persist to runs/ if the team needs it`.
  - It raises `ValueError("no text found in <file>")` when there's no text.
  - The cap is `MAX_CHUNKS = 400` per session.
- `run`: embeds the query, takes the top 4 by cosine (numpy), and renders the prompt with `{{context}}` (chunks tagged `[filename p.N]`) and `{{input}}`.
- `POST /api/apps/{name}/docs` takes multipart files and returns `{added: {file: n}, errors: {file: msg}}`. `DELETE` clears the session.

- [ ] **Step 1: tests**
  - `test_txt_chunks_and_embeds` (fake embeddings);
  - `test_empty_pdf_error`;
  - `test_cap_reached_message`;
  - `test_run_puts_top_chunks_in_prompt` (capture the request body);
  - `test_quiz_prompt_selectable`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Write the prompts. `system.md` answers only from the context and cites `[file p.N]`. `quiz.md` gives 5 multiple-choice questions with answers.
- [ ] **Step 6:** Update the page: a file drop zone when `ui: docs`.
- [ ] **Step 7:** Live check with a real PDF: a cited answer comes back, and so does a quiz.
- [ ] **Step 8:** Commit `feat: study-buddy with document Q&A and quiz`.

### Task 6: snap-sort (vision capability)

**Files:** Create `kit/capabilities/vision.py`, `apps/snap-sort/{app.yaml, prompts/{system,receipt,whiteboard}.md}`, `tests/test_vision.py`.

**Interfaces:**
- `vision.run`: sends a user message with `[{type: text}, {type: image_url, image_url: {url: req.image}}]` and role `vision`.
  - It strips ```` ```json ```` fences and parses JSON into `Result.data`.
  - On a parse failure it sets `data = {"raw": text, "parse_error": True}`.
  - No image gives `ValueError("image required")`, which the server maps to 400.

- [ ] **Step 1: tests**
  - `test_image_sent_as_data_url`;
  - `test_fenced_json_parsed`;
  - `test_invalid_json_flagged_not_500`;
  - `test_missing_image_400`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Write the prompts. Each defines its JSON shape (receipt: `merchant, date, items[{name, price}], total`).
- [ ] **Step 6:** Update the page: image upload or camera (`<input type=file accept=image/* capture>`), and the JSON shown as a table.
- [ ] **Step 7:** Live check with a photo of a receipt: the table fills.
- [ ] **Step 8:** Commit `feat: snap-sort image to structured data`.

### Task 7: voice-notes (voice capability)

**Files:** Create `kit/capabilities/voice.py`, `apps/voice-notes/{app.yaml, prompts/system.md}`, `tests/test_voice.py`. Modify `kit/server.py`.

**Interfaces:**
- `transcribe(cfg, audio: bytes, filename: str) -> str` uses role `stt` (`audio.transcriptions`).
- `speak(cfg, text: str) -> bytes` uses role `tts` (`audio.speech`, wav).
- `POST /api/apps/{name}/audio` (multipart `file`, `prompt`) returns `{transcript, text, data, audio_b64}`. It runs transcribe, then the chat capability with the transcript, then speak.
  - A TTS failure still returns the text, with `audio_b64: null`.
- `system.md` returns JSON `{summary, actions: [..]}`, parsed like vision.

- [ ] **Step 1: tests**
  - `test_audio_pipeline_returns_all_parts`;
  - `test_tts_failure_keeps_text`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. Move the JSON-fence parser from Task 6 to `kit/llm.py` as `parse_json(text) -> dict` and use it in both.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Update the page: a record button (MediaRecorder, webm), with the transcript, summary, action list and an audio player.
- [ ] **Step 6:** Live check in Safari and Chrome on the Mac: record 10 s and you hear the reply. If Lemonade's whisper rejects webm, convert in the browser to wav (a small `encodeWav` in `app.js`) and note it in the README.
- [ ] **Step 7:** Commit `feat: voice-notes speech in, summary and speech out`.

### Task 8: desk-agent (agent capability, GAIA with fallback)

**Files:** Create `kit/capabilities/agent.py`, `apps/desk-agent/{app.yaml, prompts/system.md, tools.py, sandbox/.gitkeep}`, `tests/test_agent.py`.

**Interfaces:**
- An app's `tools.py` exposes `TOOLS: list[Callable]`, which are plain typed functions with docstrings.
- `tool_schema(fn) -> dict` returns an OpenAI tool schema from `inspect.signature` and the docstring. It supports str, int, float and bool.
- `run_agent(cfg, system: str, tools: list[Callable], query: str, max_steps: int = 8) -> Result`, with `data = {"steps": [{tool, args, result}], "backend": "gaia"|"openai"}`.
- `app.yaml` key `agent_backend: auto|gaia|openai`.
  - **auto:** use GAIA if `import gaia` works and a GAIA run finishes, otherwise the OpenAI loop.
  - **GAIA wrapper:** read the installed `gaia.agents.base` source for the current `Agent` and `@tool` API and the Lemonade URL setting before writing it.
- Tool errors go back to the model as the tool result `"error: …"` and never raise out of the loop.
- desk-agent tools:
  - `list_files(path=".")`;
  - `read_file(path)` (max 20 kB);
  - `write_file(path, content)`;
  - `move_file(src, dst)`.

  All of them go through `safe_path(p) -> Path`, which resolves under `apps/desk-agent/sandbox/` and raises `ValueError` otherwise (it resolves symlinks).

- [ ] **Step 1: tests**
  - `test_tool_schema_from_signature`;
  - `test_openai_loop_calls_tool_then_answers` (scripted mock: tool_call, then final);
  - `test_max_steps_stops`;
  - `test_tool_error_returned_to_model`;
  - `test_safe_path_rejects_parent_absolute_and_symlink`;
  - `test_auto_falls_back_when_gaia_missing` (monkeypatch the import).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Update the page: show the steps as a list under the answer.
- [ ] **Step 6:** Live check on the Mac: run "sort the files in the sandbox into folders by type" with sample files in the sandbox. The files move, and the steps show. Note which backend ran and whether GAIA worked on macOS.
- [ ] **Step 7:** Commit `feat: desk-agent with sandboxed file tools`.

### Task 9: imagegen capability

**Files:** Create `kit/capabilities/imagegen.py`, `tests/test_imagegen.py`, and the template app `apps/_template/` (`app.yaml` with every key commented, plus `prompts/system.md`).

**Interfaces:** `imagegen.run` renders the prompt with role `image` (`images.generate`, `response_format=b64_json`) and puts `data = {"image_b64": ...}` in the result. The page shows `data.image_b64` as an `<img>` for any app.

- [ ] **Step 1:** Write the test `test_image_b64_returned`.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run it. Expected: PASS.
- [ ] **Step 5:** Live check: switch `_template` to `entry: imagegen` temporarily and an image shows.
- [ ] **Step 6:** Commit `feat: image generation capability and app template`.

### Task 10: Message board tool

**Files:** Create `tools/board`, `tools/board.ps1`, `.github/ISSUE_TEMPLATE/{task.md,board.md}`, `.claude/settings.json`, `tests/test_board.sh`.

**Interfaces:**
- `tools/board post <text> | read [--all] | unread | wait [--interval 30] [--timeout 1800] | whoami`.
- Env: `BOARD_ISSUE` (default: the open issue labelled `board`), `BOARD_REPO` (default: from `gh repo view`), `BOARD_LOGIN` (default: `gh api user -q .login`).
- `post` refuses text that doesn't start with `[`, using the format `[<human>'s <agent>]`.
- The cursor is the last-read comment id in `.board/cursor`. `wait` exits 0 when an unread comment mentions `@<login>` or `@all`, and prints it.
- Our own code, not copied from azizu06/hackathon-agent-board (that repo has no license).
- `.claude/settings.json`: a `SessionStart` hook running `tools/board unread || true` and the co-author setting from Global Constraints.
- `board.ps1` mirrors the same subcommands for Windows teammates.

- [ ] **Step 1:** Write `tests/test_board.sh`. It puts a stub `gh` on PATH that returns canned JSON and exits like real `gh`. The cases:
  - `unread` prints only new comments;
  - `wait` returns on a mention;
  - `post` without a prefix fails.
- [ ] **Step 2:** Run `bash tests/test_board.sh`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run it again. Expected: `ok`.
- [ ] **Step 5:** Live check (Task 12 Step 4 does it once everything is pushed): open a pinned issue labelled `board` and check that `post`, then `unread` from a second clone, shows the post.
- [ ] **Step 6:** Commit `feat: GitHub message board tool`.

### Task 11: Team docs and agent routing

**Files:** Create `README.md`, `AGENTS.md`, `CLAUDE.md` (single line `@AGENTS.md`), `docs/routing.md`, `docs/hackathon-day.md`, `t3.json`, `scripts/setup-windows.ps1`.

- [ ] **Step 1:** Write `AGENTS.md` (≤ 80 lines):
  - project map and commands (`python -m kit`, `python -m kit.smoke`, `pytest`, `tools/board …`);
  - the rules from Global Constraints;
  - an owner table (Area | Owner | Folders), left blank;
  - the board protocol (run `board unread` before each task, post on claim, done and blocked, reply only when tagged);
  - the issue/branch/PR flow from the design;
  - a pointer to `docs/routing.md`.
- [ ] **Step 2:** Write `docs/routing.md` exactly per the design's "Agent routing docs":
  - Claude Code is the default, for about 80%;
  - Codex is for small, specified issues or a second opinion;
  - Antigravity is for UI and browser checks;
  - quotas are ChatGPT Go and Google AI Plus, so when one runs out Claude takes over.
- [ ] **Step 3:** Write `docs/hackathon-day.md`:
  - the kickoff checklist: pin the board, fill in owners, a lead's Claude thread turns the idea into issues, people take issues in their folders;
  - "new app in 5 minutes": copy `apps/_template` → edit app.yaml/prompts → `--app`;
  - timeboxes: 12:30, 15:00, 17:00 and 17:30;
  - a demo checklist: Ryzen profile, offline test, Mac fallback.
- [ ] **Step 4:** Write `README.md`: what it is, a 15-minute setup for Mac and Windows, the profiles, the capabilities table, the example apps, the playground, how to add an app or tool, troubleshooting (the Lemonade 503, models not pulled, webm audio).
- [ ] **Step 5:** Write `t3.json`. Read T3 Code's current docs (or `t3 project --help` and the repo docs) for the schema first. It should have a worktree setup that creates `.venv` and installs requirements, and scripts `run`, `smoke`, `test` and `playground`. If the schema can't be confirmed, skip the file and put the four commands in AGENTS.md.
- [ ] **Step 6:** Write `scripts/setup-windows.ps1`, which mirrors setup-mac.sh (winget for Lemonade, py -3.11 venv, pull models for `--Profile ryzen|cpu`).
- [ ] **Step 7:** Check: a fresh clone into `/tmp/lk`, following only the README, gives `python -m kit.smoke` all PASS. Write down any step that needed knowledge the README doesn't give, then fix the README.
- [ ] **Step 8:** Commit `docs: README, agent rules, routing, hackathon day guide`.

### Task 12: Guardrails, lint and lessons

Spec: design.md "Guardrails and lessons". Port the ideas, not Nexus-specific rules (no CT104, Pegasus or Downloads rules).

**Files:**
- Create: `.claude/hooks/{guard.py,py.sh}`, `.githooks/{pre-commit,commit-msg}`, `pyproject.toml`, `requirements-dev.txt` (pytest, pytest-xdist, ruff), `.env.example`, `docs/lessons.md`, `tests/test_guard_hook.py`, `tests/test_repo_rules.py`, `tests/test_githooks.sh`.
- Modify: `.claude/settings.json` (add PreToolUse on `Bash|PowerShell|Grep|Read|Write|Edit` → `sh "$CLAUDE_PROJECT_DIR/.claude/hooks/py.sh" "$CLAUDE_PROJECT_DIR/.claude/hooks/guard.py"`), `tests/conftest.py` (socket guard), `scripts/setup-*.{sh,ps1}` (`git config core.hooksPath .githooks`, install dev requirements), `AGENTS.md` (working agreement and lessons loop).

**Interfaces:**
- `guard.check(event: dict) -> str | None` returns the block reason. `main()` reads the hook JSON on stdin, and on a block prints the reason to stderr and exits 2. Anything it can't parse passes.
- `py.sh`: `if command -v py >/dev/null 2>&1; then exec py -3 "$@"; else exec python3 "$@"; fi`.

- [ ] **Step 1: tests** `tests/test_guard_hook.py`, one per rule, each with a blocked case and a safe case:
  - `pytest -q | tail -1 && git commit -m x` is blocked; `pytest -q` alone passes;
  - `git add -A` is blocked; `git add kit/llm.py` passes;
  - `sed -i 's/a/b/' kit/x.py` is blocked;
  - `python -c "...replace(...)...write_text..." kit/x.py` is blocked;
  - `cat >> kit/x.py <<EOF` is blocked;
  - `cat .env` is blocked, and a Read of `.env` is blocked;
  - a Grep over the repo root without `!**/*.env` is blocked, and with it passes;
  - a Write of LF content over a CRLF file is blocked;
  - an unparseable event passes.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement `guard.py` and `py.sh`.
- [ ] **Step 4:** Run them. Expected: pass. Then pipe a real `git add -A` event JSON into the hook and confirm it exits 2.
- [ ] **Step 5: tests** `tests/test_repo_rules.py`, covering the 5 conventions listed in the design. Run it on the current repo and fix what it finds.
- [ ] **Step 6:** Add the conftest socket guard: monkeypatch `socket.socket.connect` to allow only `127.0.0.1`, `::1` and `localhost`, and raise otherwise. Run the full `pytest -q`. Expected: all pass.
- [ ] **Step 7:** Write the git hooks, then `tests/test_githooks.sh`:
  - in a temp repo with `core.hooksPath`, a commit message with `Co-Authored-By: X` is rejected;
  - a plain commit message passes;
  - an unformatted `.py` is rejected by pre-commit.

  Run `bash tests/test_githooks.sh`. Expected: `ok`.
- [ ] **Step 8:** Run `ruff check . && ruff format --check .` and fix everything, so the whole repo is clean.
- [ ] **Step 9:** Write `docs/lessons.md` with the format line `YYYY-MM-DD | mistake | rule` and the Nexus lessons that apply, each one line: commit-on-red pipe, `sed -i` swaps, heredoc backslashes, CRLF rewrites, env files printed, `git add -A` sweeping others' work. Add the working agreement to `AGENTS.md`.
- [ ] **Step 10:** Commit `chore: guard hook, git hooks, ruff, repo-rule tests, lessons`.

### Task 13: Publish and final check

- [ ] **Step 1:** Run `pytest -q`, `bash tests/test_board.sh`, `bash tests/test_githooks.sh` and `ruff check .`, each as its own command. Expected: all pass with 0 failed. Read the output before going on.
- [ ] **Step 2:** Run `git log --format='%an %ae%n%b' | grep -i co-authored` and expect no output. Then `git log --format=%an | sort -u` should show David only.
- [ ] **Step 3:** Run `git push origin main` (the private repo was created with the docs).
- [ ] **Step 4:** Do the board live check from Task 10 Step 5.
- [ ] **Step 5:** Final live run on the Mac: all 4 example apps and the playground in the browser, each with one real input. Report what worked, which models were used and anything left unverified (the Ryzen profile is expected to be unverified).
