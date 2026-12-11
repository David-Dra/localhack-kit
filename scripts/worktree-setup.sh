#!/usr/bin/env bash
# Make a fresh checkout or git worktree ready for coding: .venv with the dev requirements and the git hooks.
# Any agent harness (or a person) can run it after creating a worktree:  bash scripts/worktree-setup.sh
# Models and Lemonade are not touched: those are machine-wide (scripts/setup-mac.sh / setup-windows.ps1).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Python 3.11+. Hooks often run in a non-login shell without Homebrew on PATH, where `python3` is macOS's 3.9.
ok_py() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; }
PY=""
for cand in python3.13 python3.12 python3.11 python3 \
  /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 \
  /usr/local/bin/python3.13 /usr/local/bin/python3.12 /usr/local/bin/python3.11; do
  if command -v "$cand" >/dev/null 2>&1 && ok_py "$cand"; then PY="$(command -v "$cand")"; break; fi
done
[[ -n "$PY" ]] || { echo "worktree-setup: Python 3.11+ not found. Run scripts/setup-mac.sh (or install python@3.12)." >&2; exit 1; }

# A .venv made earlier with an older Python can't install the requirements: make it again.
if [[ -d .venv ]] && ! ok_py .venv/bin/python; then
  echo "worktree-setup: .venv uses Python < 3.11, making it again with $PY"
  rm -rf .venv
fi
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements-dev.txt
git config core.hooksPath .githooks
echo "venv ready ($(.venv/bin/python --version))"
