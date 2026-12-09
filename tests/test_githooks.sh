#!/usr/bin/env bash
# Tests for .githooks (commit-msg, pre-commit) in a throwaway repo. No network. Run: bash tests/test_githooks.sh -> "ok"
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

export RUFF="$ROOT/.venv/bin/ruff"
[[ -x "$RUFF" ]] || RUFF="$ROOT/.venv/Scripts/ruff.exe"
[[ -x "$RUFF" ]] || { echo "ruff missing: .venv/bin/python -m pip install -r requirements-dev.txt" >&2; exit 1; }

cd "$T"
git init -q
git config user.name "Hook Test"
git config user.email "hooks@example.invalid"
git config commit.gpgsign false
cp -R "$ROOT/.githooks" .githooks
git config core.hooksPath .githooks

fail() { echo "FAIL: $*" >&2; exit 1; }
commits() { git rev-list --count HEAD 2>/dev/null || echo 0; }

# --- commit-msg
echo a >a.txt && git add a.txt
git commit -q -m "feat: plain message" || fail "a plain message was rejected"
[[ "$(commits)" == 1 ]] || fail "plain commit missing"

echo b >b.txt && git add b.txt
if git commit -q -m "feat: b" -m "Co-Authored-By: Someone <x@example.com>" 2>err.txt; then
  fail "Co-Authored-By trailer was accepted"
fi
grep -q "only your own name" err.txt || fail "commit-msg gave no reason: $(cat err.txt)"

if git commit -q -m "feat: b" -m "🤖 Generated with [Some Tool](https://example.com)" 2>/dev/null; then
  fail "a 'Generated with' line was accepted"
fi
git commit -q -m "feat: b" -m "co-authored-by text inside a sentence is fine" || fail "mid-sentence mention rejected"
[[ "$(commits)" == 2 ]] || fail "expected 2 commits"

# A verbose commit's diff (below the scissors line) may contain the words; only the message counts.
printf 'feat: verbose\n\n# ------------------------ >8 ------------------------\n+Co-Authored-By: x\n' >msg.txt
bash .githooks/commit-msg msg.txt || fail "text below the scissors line was checked"

# --- pre-commit (ruff on staged Python)
printf 'x=1\n' >bad_format.py && git add bad_format.py
if git commit -q -m "feat: unformatted" 2>err.txt; then fail "unformatted .py was accepted"; fi
grep -q "bad_format.py" err.txt || fail "pre-commit did not name the file: $(cat err.txt)"
git rm -q --cached bad_format.py

printf 'import os\n' >unused.py && git add unused.py
if git commit -q -m "feat: lint error" 2>/dev/null; then fail "a ruff lint error was accepted"; fi
git rm -q --cached unused.py

printf 'x = 1\n' >good.py && git add good.py
git commit -q -m "feat: formatted python" || fail "a clean .py was rejected"

# The staged version counts, not the working copy.
printf 'y = 2\n' >half.py && git add half.py && printf 'y=2\n' >half.py
git commit -q -m "feat: staged version is clean" || fail "pre-commit checked the working copy instead of the index"
[[ "$(commits)" == 4 ]] || fail "expected 4 commits, got $(commits)"

echo ok
