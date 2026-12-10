#!/usr/bin/env bash
# Make a fresh checkout or git worktree ready for coding: .venv with the dev requirements and the git hooks.
# Any agent harness (or a person) can run it after creating a worktree:  bash scripts/worktree-setup.sh
# Models and Lemonade are not touched: those are machine-wide (scripts/setup-mac.sh / setup-windows.ps1).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PY="$(command -v python3.13 || command -v python3.12 || command -v python3.11 || command -v python3)"
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements-dev.txt
git config core.hooksPath .githooks
echo "venv ready"
