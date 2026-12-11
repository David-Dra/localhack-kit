#!/usr/bin/env bash
# Set up Kit's desktop bubble (desktop/bubble.py) on Ubuntu with GNOME. Safe to run again.
#   bash desktop/install.sh                                 check GTK + WebKitGTK (asks before apt installs them)
#   bash desktop/install.sh --shortcut '<Ctrl><Alt>space'   that key opens/hides the chat
#   bash desktop/install.sh --talk-shortcut '<Shift><Super>F23'   that key talks (F23+Shift+Super: the Copilot key on
#                                                           many laptops; check yours with `sudo evtest`)
#   bash desktop/install.sh --autostart                     start the bubble at login
# The kit itself still runs from its .venv (python -m kit); the bubble only shows its page.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT="$(pwd)"
BUBBLE="$ROOT/desktop/bubble.py"
PY=/usr/bin/python3   # the system Python: python3-gi is built for it, not for the kit's .venv

SHORTCUT="" TALK="" AUTOSTART=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --shortcut) SHORTCUT="${2:?--shortcut needs a key, like '<Ctrl><Alt>space'}"; shift 2 ;;
    --talk-shortcut) TALK="${2:?--talk-shortcut needs a key}"; shift 2 ;;
    --autostart) AUTOSTART=1; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "install.sh: unknown option $1 (see --help)" >&2; exit 2 ;;
  esac
done

# ---------- GTK 3 + WebKitGTK 4.1 for the system Python ----------
has_gtk() {
  "$PY" -c 'import gi; gi.require_version("Gtk", "3.0"); gi.require_version("WebKit2", "4.1"); from gi.repository import Gtk, WebKit2' 2>/dev/null
}
# python3-gi + GTK + WebKitGTK; the GStreamer pieces let WebKit open the microphone through PipeWire.
PKGS=(python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-pipewire)
if has_gtk; then
  echo "✓ GTK 3 and WebKitGTK 4.1 found"
else
  echo "The bubble needs: ${PKGS[*]}"
  read -r -p "Install them with apt now (asks for your password)? [y/N] " ok
  [[ "$ok" =~ ^[Yy]$ ]] || { echo "Not installed. Run: sudo apt install ${PKGS[*]}"; exit 1; }
  sudo apt-get install -y "${PKGS[@]}"
  has_gtk || { echo "install.sh: GTK/WebKitGTK still not importable from $PY" >&2; exit 1; }
fi

# ---------- GNOME keyboard shortcuts (Settings → Keyboard → Custom Shortcuts shows them) ----------
add_shortcut() {   # id, name, key, bubble.py flag
  local base=org.gnome.settings-daemon.plugins.media-keys
  local path="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/kit-bubble-$1/"
  local list
  list="$(gsettings get "$base" custom-keybindings)"
  if [[ "$list" != *"$path"* ]]; then
    list="$("$PY" -c 'import ast, sys
items = ast.literal_eval(sys.argv[1].removeprefix("@as ").strip())
print(str(items + [sys.argv[2]]))' "$list" "$path")"
    gsettings set "$base" custom-keybindings "$list"
  fi
  local schema="$base.custom-keybinding:$path"
  gsettings set "$schema" name "$2"
  gsettings set "$schema" command "$PY '$BUBBLE' $4"
  gsettings set "$schema" binding "$3"
  echo "✓ $3 → $2"
}
if [[ -n "$SHORTCUT$TALK" ]] && ! command -v gsettings >/dev/null; then
  echo "install.sh: gsettings not found; shortcuts need GNOME" >&2; exit 1
fi
[[ -n "$SHORTCUT" ]] && add_shortcut toggle "Kit: open or hide" "$SHORTCUT" --toggle
[[ -n "$TALK" ]] && add_shortcut talk "Kit: talk" "$TALK" --talk

# ---------- start at login ----------
if [[ "$AUTOSTART" == 1 ]]; then
  dir="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
  mkdir -p "$dir"
  cat > "$dir/kit-bubble.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Kit bubble
Comment=Kit's floating assistant (localhack-kit)
Exec=$PY "$BUBBLE"
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF
  echo "✓ starts at login ($dir/kit-bubble.desktop)"
fi

echo
echo "Start the kit, then the bubble:"
echo "  .venv/bin/python -m kit --profile <your profile>"
echo "  $PY desktop/bubble.py"
