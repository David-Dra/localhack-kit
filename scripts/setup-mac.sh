#!/usr/bin/env bash
# localhack-kit Mac setup. Safe to run again: every step checks before it acts.
#   bash scripts/setup-mac.sh [--profile mac|ryzen|cpu] [--yes] [--bench] [--big]
# --yes answers "y" to install prompts (Python via brew, Lemonade .pkg).
# --bench also pulls the profile's `bench:` models (extra chat models for the benchmark page, ~19 GB on mac).
# --big also pulls `big:` and `extra:` (bigger chat models and better speech/image models, ~73 GB on mac).
set -euo pipefail

PROFILE="mac"
ASSUME_YES=0
BENCH=0
BIG=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile) PROFILE="$2"; shift 2 ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --bench) BENCH=1; shift ;;
    --big) BIG=1; shift ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ok()   { printf '  \033[32mok\033[0m   %s\n' "$*"; }
info() { printf '  ..   %s\n' "$*"; }
fail() { printf '  \033[31mFAIL\033[0m %s\n' "$*" >&2; exit 1; }
ask()  {
  [[ $ASSUME_YES -eq 1 ]] && return 0
  local reply
  read -r -p "  ??   $* [y/N] " reply || true
  [[ "$reply" =~ ^[Yy]$ ]]
}

echo "== base tools"
if [[ -x /opt/homebrew/bin/brew ]]; then eval "$(/opt/homebrew/bin/brew shellenv)"; fi
command -v brew >/dev/null || fail "Homebrew missing. Install it from https://brew.sh, then re-run."
ok "brew $(brew --version | head -1 | awk '{print $2}')"

git --version >/dev/null 2>&1 || fail "git missing. Run: xcode-select --install"
ok "$(git --version)"
if [[ -z "$(git config user.name || true)" ]]; then
  fail "git user.name not set. Run: git config --global user.name 'Your Name' (and user.email)"
fi
ok "git user: $(git config user.name)"

PY=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null && "$cand" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    PY="$(command -v "$cand")"; break
  fi
done
if [[ -z "$PY" ]]; then
  if ask "Python 3.11+ not found. Install python@3.12 with brew?"; then
    brew install python@3.12
    PY="$(brew --prefix)/bin/python3.12"
  else
    fail "Python 3.11+ required."
  fi
fi
ok "python $("$PY" -c 'import platform; print(platform.python_version())') ($PY)"

command -v gh >/dev/null || fail "gh missing. Run: brew install gh"
gh auth status >/dev/null 2>&1 || fail "gh not logged in. Run: gh auth login"
ok "gh logged in as $(gh api user -q .login)"

echo "== Lemonade"
export PATH="/usr/local/bin:$PATH"
if ! command -v lemonade >/dev/null; then
  if ask "Lemonade not installed. Download the latest macOS .pkg and install it (needs an admin password)?"; then
    tmp="$(mktemp -d)"
    gh release download --repo lemonade-sdk/lemonade --pattern '*-Darwin.pkg' --dir "$tmp"
    pkg="$(ls "$tmp"/*.pkg)"
    pkgutil --check-signature "$pkg" | grep -q 'Notarization: trusted' || fail "Lemonade .pkg is not notarized: $pkg"
    sudo installer -pkg "$pkg" -target /
    rm -rf "$tmp"
  else
    fail "Lemonade required. Get it from https://lemonade-server.ai"
  fi
fi
ok "$(lemonade --version)"

echo "== Python venv"
if [[ ! -x .venv/bin/python ]]; then
  "$PY" -m venv .venv
  info "created .venv"
fi
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements-dev.txt
ok "requirements (+ dev: pytest, ruff) installed in .venv"

echo "== browser files (web/vendor, each checked against a pinned SHA-256)"
.venv/bin/python scripts/fetch_vendor.py || fail "scripts/fetch_vendor.py failed (see above)"

git config core.hooksPath .githooks
ok "git hooks on (.githooks: ruff on commit, no co-author lines)"

# Read the profile with the venv's PyYAML so bash never parses YAML.
PROFILE_FILE="profiles/$PROFILE.yaml"
[[ -f "$PROFILE_FILE" ]] || fail "no such profile: $PROFILE_FILE"
URL="$(.venv/bin/python -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["lemonade_url"].rstrip("/"))' "$PROFILE_FILE")"
MODELS="$(.venv/bin/python -c '
import sys, yaml
p = yaml.safe_load(open(sys.argv[1]))
extra = (p.get("bench") or []) if sys.argv[2] == "1" else []
big = [*(p.get("big") or []), *(p.get("extra") or [])] if sys.argv[3] == "1" else []
print("\n".join(dict.fromkeys([*p["models"].values(), *extra, *big])))' "$PROFILE_FILE" "$BENCH" "$BIG")"

echo "== Lemonade server ($URL)"
for _ in $(seq 1 20); do
  curl -fsS "$URL/health" >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS "$URL/health" >/dev/null 2>&1 || fail "Lemonade server not answering at $URL/health. Start the Lemonade app (or: sudo launchctl kickstart -k system/ai.lemonadeserver.server)."
ok "server up"

# Backends (llama.cpp, whisper.cpp, ...) normally install on first use; do it now so the event needs no internet.
# Only the recipes this profile's models use.
RECIPES="$(curl -fsS "$URL/models?show_all=true" | .venv/bin/python -c '
import json, sys
want = set(sys.argv[1].split())
print(" ".join(sorted({m["recipe"] for m in json.load(sys.stdin)["data"] if m["id"] in want})))' "$(echo $MODELS)")"
for recipe in $RECIPES; do
  spec="$(lemonade backends 2>/dev/null | awk -v r="$recipe" '$1 == r && $5 == "installable" {print $1 ":" $2; exit}')"
  if [[ -n "$spec" ]]; then
    info "installing backend $spec"
    lemonade backends install "$spec"
  fi
done
ok "backends ready: $RECIPES"

echo "== models for profile '$PROFILE' (pulled now so the event needs no internet)"
while read -r model; do
  [[ -z "$model" ]] && continue
  if lemonade list --downloaded 2>/dev/null | awk '{print $1}' | grep -qx "$model"; then
    ok "$model (already downloaded)"
  else
    # A `custom:` model (one Lemonade doesn't list here) is registered as user.<name> from its checkpoints.
    args=()
    while IFS= read -r a; do [[ -n "$a" ]] && args+=("$a"); done < <(.venv/bin/python -c '
import sys, yaml
c = (yaml.safe_load(open(sys.argv[1])).get("custom") or {}).get(sys.argv[2])
if c:
    print("\n".join(["user." + sys.argv[2], "--recipe", c["recipe"]]
                    + [x for t, ck in c["checkpoints"].items() for x in ("--checkpoint", t, ck)]
                    + [x for lb in c.get("labels") or [] for x in ("--label", lb)]))' "$PROFILE_FILE" "$model")
    info "pulling $model"
    if [[ ${#args[@]} -gt 0 ]]; then
      lemonade pull "${args[@]}" </dev/null
    else
      lemonade pull "$model" </dev/null
    fi
    ok "$model"
  fi
done <<< "$MODELS"

echo "== check"
curl -fsS "$URL/models" | .venv/bin/python -c 'import json, sys; [print("  -", m["id"]) for m in json.load(sys.stdin)["data"]]'

echo "== Lemonade router (user.Kit-Router: registers a definition, downloads nothing)"
.venv/bin/python -m kit.router --profile "$PROFILE" || info "router not registered (see above); the kit works without it"

echo "== coding agents"
zsh -lc 'command -v claude codex agy' || info "some agent CLIs missing (fine for teammates who don't use them)"

echo "setup ok"
