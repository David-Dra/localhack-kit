#!/bin/sh
# Run a Python script with whatever Python 3 this machine has: the py launcher on Windows, python3 elsewhere.
if command -v py >/dev/null 2>&1; then exec py -3 "$@"; else exec python3 "$@"; fi
