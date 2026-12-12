# Lessons

One line per lesson: `YYYY-MM-DD | mistake | rule`. Agents add one after any correction. When a lesson repeats,
promote it into code: the agent guard (`tools/guard.py`), a git hook (`.githooks/`) or a repo-rule test
(`tests/test_repo_rules.py`), and note that here.

## Carried over from earlier projects
2026-12-10 | `pytest -q \| tail -1 && git commit` committed on red: the pipe returned tail's exit code | Run tests as their own command, read the result, commit separately. → guard hook
2026-12-10 | `sed -i` swaps mangled `\n` and backslashes in code | Edit code with the Edit tool only. → guard hook
2026-12-10 | Heredoc (`cat >> file <<EOF`) and Python replace-and-write edits mangled backslashes | Edit tool only; heredocs only for new non-code files. → guard hook
2026-12-10 | A Write turned a CRLF file into LF: whole-file diff, review impossible | Keep the file's line endings; check `git diff --stat` before committing. → guard hook, repo-rule test
2026-12-10 | An agent printed `.env` into the chat and leaked tokens | Never print or grep env files; names live in `.env.example`. → guard hook
2026-12-10 | `git add -A` swept a teammate's uncommitted work into a commit | Stage files by name. → guard hook

## From building this kit
2026-12-10 | `sed -i` used on `web/style.css` despite the rule (no guard yet) | Rules not enforced by code get broken under time pressure. → guard hook
2026-12-10 | desk-agent with a loose prompt: GAIA and the small model claimed "sorted all files" after 0 moves | Agent prompts say: act with tools, handle every item, verify with a final listing, report only what tools did. Show the steps in the UI.
2026-12-10 | Calling a model Lemonade lists but hasn't downloaded starts a multi-GB download mid-request | Pull every profile model in setup; smoke never calls a missing model.
2026-12-10 | Lemonade's Whisper returned HTTP 500 for webm/m4a | Convert audio to 16 kHz mono WAV in the browser before upload.
2026-12-10 | bash 3.2 (macOS): `set -e` doesn't reach into `$(...)`, and `f \|\| echo` disables it inside `f` | Resolve config in the main shell; never call a function that must fail fast as `f \|\| ...`. Test with `/bin/bash`.
2026-12-10 | A CSS rule `.data .x img` silently beat a new `.gen-image` class (specificity) | Check the result in the browser at real size, not just that it renders.
2026-12-10 | `tools/board` right after `gh issue create` said "no board issue": GitHub's issue list lags a few seconds | Error messages for just-created GitHub objects say "wait a few seconds and retry".
2026-12-10 | Appended a test with `cat >> file <<EOF` (the guard hook blocked it) | Code changes go through the Edit tool, appends too.
2026-12-10 | GAIA 0.27 denied the app's own `write_file` (name on its gated list, nobody to approve); no test ran real GAIA | Test integrations against the installed library, not only fakes; un-gate only the app's own tool names.
2026-12-10 | Repo rules read tracked files, so pytest before `git add` missed a new PNG that broke `main` (#22) | Re-run pytest after staging new files, right before the commit.
2026-12-10 | test_main ran main(), which left the offline guard on process-wide; test_offline failed only when both shared a worker | Anything that patches the process (sockets, signals) is undone in a fixture teardown; run `pytest -n0` once before merging.
2026-12-10 | Sentinel, asked about tickets/ticket-4471.txt, invented a ticket and passed it to scan_text ("a ticket" was in its docstring); unit tests can't see this | Tool docstrings say when NOT to use them; run each demo question live (docs/demo.md) after changing a prompt or tool.
2026-12-10 | Router topics at 0.45 sent "hi" to MedGemma (0.54) and "Reply with: ok" to the reasoning model; fakes can't show this | Gate embedding topics with `min_chars`, and run a spread of real prompts through `/routing/validate` before changing a threshold.
2026-12-10 | Personal notes (agent routing for one person's tools, build plan with devices and subscriptions) were committed to the shared repo | The repo holds only what a teammate needs; personal workflow notes stay outside it. → repo-rule test
2026-12-11 | I treated a request for speaker text as a pitch-deck rewrite and followed the model-selection framing | Confirm the requested artifact and audience first; keep submitted slides unchanged when the user asks for speaker notes only.
2026-12-11 | I put an integration test in a module whose fixtures were local to another test file | Keep fixtures in `conftest.py` or place integration tests beside their owning fixtures.
2026-12-11 | A fixture replacement changed a substring inside a larger XML amount | In textual fixtures, replace longer exact values before shorter overlapping values.
2026-12-11 | A search-score comprehension exceeded the repo's line limit | Format multi-term scoring expressions across lines before running Ruff.
2026-12-11 | I hand-formatted a set comprehension and result mapping differently from Ruff | Let `ruff format --check` guide the final layout before staging.
2026-12-11 | The commit hook rejected a changed test file because Ruff formatting had not been run | Format changed Python files before staging and committing.
