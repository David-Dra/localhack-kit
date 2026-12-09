# Mac setup

One command, safe to re-run:

```bash
bash scripts/setup-mac.sh            # mac profile
bash scripts/setup-mac.sh --profile cpu
```

## What it does
1. **Base tools**: checks Homebrew, git (and that `git config user.name` is set), Python 3.11+ (offers
   `brew install python@3.12` if missing), and `gh auth status`. It stops with the exact fix command if one is missing.
2. **Lemonade**: if the `lemonade` CLI is missing, it asks y/N, downloads the latest macOS `.pkg` from
   `lemonade-sdk/lemonade` releases, checks it's Apple-notarized and installs it with `sudo installer` (admin password).
   The package installs a system service (`ai.lemonadeserver.server`) that keeps the server running on
   `http://localhost:13305`, plus a menu-bar tray app.
3. **venv**: creates `.venv` and installs `requirements.txt`.
4. **Backends and models**: installs the Lemonade backends the profile needs (llama.cpp, whisper.cpp, kokoro,
   sd-cpp on Metal) and runs `lemonade pull` for every model in `profiles/<profile>.yaml` (~9.3 GB for `mac`).
   **Run this before the event**: venue Wi-Fi may be bad, and nothing at runtime needs internet.
5. **Check**: lists the models the server reports, prints which coding-agent CLIs are on the PATH
   (`claude`, `codex`, `agy`) and ends with `setup ok`.

## Already done (not part of the script)
T3 Code on the Mac is paired with David's PC and phone, and Claude Code, Codex and Antigravity are logged in.
The repo lives at `~/dev/localhack-kit` and is a T3 project.

## Notes
- Non-admin macOS accounts can't run `sudo`. Use an admin account for the Lemonade `.pkg` step (or ask an admin),
  then re-run the script as yourself.
- Lemonade telemetry is off by default (`lemonade telemetry` toggles it).
