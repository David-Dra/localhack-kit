#!/bin/sh
# Run a Python script with whatever Python 3 this machine has: the py launcher on Windows, python3 elsewhere.
# Used by agent-harness hooks (e.g. tools/guard.py), which may run before the venv exists.
if command -v py >/dev/null 2>&1; then exec py -3 "$@"; else exec python3 "$@"; fi
