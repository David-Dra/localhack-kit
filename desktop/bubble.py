"""Kit's desktop bubble on Ubuntu (GNOME): web/bubble.html in a small transparent window that stays on top.

Run it with the system Python, not the kit's .venv: GTK and WebKit come from apt (desktop/install.sh checks them).
    python3 desktop/bubble.py              start it (the kit must be running: python -m kit)
    python3 desktop/bubble.py --toggle     open or hide the chat; bind it to a key (install.sh --shortcut does)
    python3 desktop/bubble.py --talk       open and start listening (push to talk)
    python3 desktop/bubble.py --quit
A second call reaches the running bubble over D-Bus (Gtk.Application), so the shortcut never starts a second one.

GNOME on Wayland lets no window keep itself above others or pick its own position, so the window runs through
XWayland (GDK_BACKEND=x11), where GNOME honours both. The window is only as big as the orb until the chat opens: the
page asks for room ("open"), the window grows from the orb's corner (towards the screen's middle when the orb sits
near an edge), and the page shows the panel. Dragging the orb moves the window; its place is kept in
~/.config/kit-bubble/state.json. Only the kit's own page may use the microphone, and only for audio.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit

APP_ID = "ai.localhack.KitBubble"
DEFAULT_URL = "http://127.0.0.1:8000/bubble.html"
COLLAPSED = 120  # the window around the orb (72 px, 24 px from each side: web/bubble.html, body.bare)
OPEN_SIZE = (440, 740)  # the window with the chat panel (392 px wide) above or below the orb
MARGIN = 16  # first place: this far from the work area's bottom-right corner
RETRY_S = 3  # the kit isn't up yet: try again this often
OFFLINE = (
    "<body style='margin:0;background:transparent'><div title='Kit is not running (python -m kit)' "
    "style='position:fixed;right:24px;bottom:24px;width:72px;height:72px;border-radius:50%;background:#475569'>"
    "</div></body>"
)
APT = "sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1"


# ---------- geometry (pure, tested in tests/test_desktop_bubble.py) ----------
@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int


def clamp(r: Rect, work: Rect) -> Rect:
    """Keep a window inside the work area (the screen without GNOME's top bar and dock)."""
    x = min(max(r.x, work.x), work.x + work.w - r.w)
    y = min(max(r.y, work.y), work.y + work.h - r.h)
    return Rect(x, y, r.w, r.h)


def home(work: Rect) -> Rect:
    """The orb's first place: the work area's bottom-right corner."""
    return Rect(work.x + work.w - COLLAPSED - MARGIN, work.y + work.h - COLLAPSED - MARGIN, COLLAPSED, COLLAPSED)


def opened(orb: Rect, work: Rect, size: tuple[int, int] = OPEN_SIZE) -> tuple[Rect, bool, bool]:
    """The open window for the orb's window `orb`: it shares the orb's corner, so the orb stays where it is, and
    grows up and left unless there's no room that way (flip_x: grows right, flip_y: grows down)."""
    w, h = min(size[0], work.w), min(size[1], work.h)
    flip_x = orb.x + orb.w - w < work.x
    flip_y = orb.y + orb.h - h < work.y
    x = orb.x if flip_x else orb.x + orb.w - w
    y = orb.y if flip_y else orb.y + orb.h - h
    return clamp(Rect(x, y, w, h), work), flip_x, flip_y


def page_url(base: str, app: str | None) -> str:
    query = {"shell": "1"} | ({"app": app} if app else {})
    return f"{base}{'&' if '?' in base else '?'}{urlencode(query)}"


def same_origin(a: str | None, b: str) -> bool:
    if not a:
        return False
    pa, pb = urlsplit(a), urlsplit(b)
    return (pa.scheme, pa.hostname, pa.port) == (pb.scheme, pb.hostname, pb.port)


def state_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "kit-bubble" / "state.json"


def load_place(path: Path) -> tuple[int, int] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data["x"]), int(data["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_place(path: Path, x: int, y: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"x": x, "y": y}), encoding="utf-8")
    except OSError:
        pass  # a read-only home only costs the remembered place


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="bubble.py", description="Kit's floating assistant on the desktop.")
    p.add_argument("--url", default=os.environ.get("KIT_BUBBLE_URL", DEFAULT_URL), help="the kit's bubble page")
    p.add_argument("--app", default=os.environ.get("KIT_BUBBLE_APP"), help="the kit app to ask (default homebase)")
    act = p.add_mutually_exclusive_group()
    act.add_argument("--toggle", action="store_true", help="open or hide the chat")
    act.add_argument("--talk", action="store_true", help="open the chat and start listening")
    act.add_argument("--quit", action="store_true", help="close the bubble")
    p.add_argument("--debug", action="store_true", help="allow the web inspector (right click)")
    return p.parse_args(argv)


# ---------- the window (GTK 3 + WebKitGTK 4.1, from apt) ----------
def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parse_args(argv)  # a typo fails here, not inside the running bubble
    os.environ.setdefault("GDK_BACKEND", "x11")  # XWayland: see the module docstring
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2
    except (ImportError, ValueError) as e:
        print(f"bubble: GTK or WebKitGTK is missing ({e}). Install them with:\n  {APT}", file=sys.stderr)
        return 1

    class Bubble(Gtk.Application):
        def __init__(self):
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.win = None
            self.view = None
            self.url = DEFAULT_URL
            self.orb = Rect(0, 0, COLLAPSED, COLLAPSED)  # the collapsed window; the open one is derived from it
            self.is_open = False
            self.flips = (False, False)
            self.drag_from: tuple[Rect, Rect] | None = None
            self.retry = 0

        # A call from the command line, this process's own or a later one forwarded over D-Bus.
        def do_command_line(self, command_line):
            args = parse_args(command_line.get_arguments()[1:])
            if args.quit:
                self.quit()
                return 0
            if self.win is None:
                self.build(args)
            if args.toggle:
                self.js("window.kitBubble && kitBubble.toggle()")
            elif args.talk:
                self.js("window.kitBubble && kitBubble.talk()")
            if args.toggle or args.talk:
                self.win.present_with_time(Gdk.CURRENT_TIME)
            return 0

        def build(self, args):
            self.url = page_url(args.url, args.app)
            win = self.win = Gtk.ApplicationWindow(application=self, title="Kit")
            win.set_decorated(False)
            win.set_keep_above(True)
            win.set_skip_taskbar_hint(True)
            win.set_skip_pager_hint(True)
            win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
            win.stick()  # on every workspace
            screen = win.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                win.set_visual(visual)
            css = Gtk.CssProvider()
            css.load_from_data(b"window, window.background { background-color: transparent; }")
            Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

            manager = WebKit2.UserContentManager()
            manager.connect("script-message-received::kit", self.on_message)
            manager.register_script_message_handler("kit")
            view = self.view = WebKit2.WebView.new_with_user_content_manager(manager)
            view.set_background_color(Gdk.RGBA(0, 0, 0, 0))
            s = view.get_settings()
            s.set_enable_media_stream(True)  # getUserMedia, for 🎙
            s.set_media_playback_requires_user_gesture(False)  # the spoken answer plays without a click
            s.set_enable_developer_extras(args.debug)
            view.connect("permission-request", self.on_permission)
            view.connect("decide-policy", self.on_policy)
            view.connect("load-failed", self.on_load_failed)
            view.connect("context-menu", lambda *_: not args.debug)
            win.add(view)

            work = self.workarea()
            place = load_place(state_file())
            self.orb = clamp(Rect(*place, COLLAPSED, COLLAPSED), work) if place else home(work)
            self.apply(self.orb)
            win.show_all()
            view.load_uri(self.url)

        # ---------- helpers ----------
        def workarea(self) -> Rect:
            display = Gdk.Display.get_default()
            gdk_win = self.win.get_window() if self.win else None
            monitor = (gdk_win and display.get_monitor_at_window(gdk_win)) or display.get_primary_monitor()
            monitor = monitor or display.get_monitor(0)
            a = monitor.get_workarea()
            return Rect(a.x, a.y, a.width, a.height)

        def apply(self, r: Rect):
            self.win.resize(r.w, r.h)
            self.win.move(r.x, r.y)

        def js(self, code: str):
            if hasattr(self.view, "evaluate_javascript"):  # WebKitGTK 2.40+
                self.view.evaluate_javascript(code, -1, None, None, None, None, None)
            else:
                self.view.run_javascript(code, None, None, None)

        # ---------- the page's requests (bubble.js: post({type, ...})) ----------
        def on_message(self, _manager, result):
            value = result.get_js_value() if hasattr(result, "get_js_value") else result
            try:
                msg = json.loads(value.to_string())
            except ValueError:
                return
            kind = msg.get("type")
            if kind == "open":
                rect, fx, fy = opened(self.orb, self.workarea())
                self.is_open, self.flips = True, (fx, fy)
                self.apply(rect)
                flags = json.dumps({"flipX": fx, "flipY": fy})
                GLib.timeout_add(60, lambda: self.js(f"kitBubble.shown({flags})") and False)  # once the window grew
            elif kind == "closed":
                self.is_open = False
                self.apply(self.orb)
            elif kind == "drag-start":
                x, y = self.win.get_position()
                w, h = self.win.get_size()
                self.drag_from = (self.orb, Rect(x, y, w, h))
            elif kind == "drag" and self.drag_from:
                orb0, win0 = self.drag_from
                dx, dy = int(msg.get("dx", 0)), int(msg.get("dy", 0))
                work = self.workarea()
                moved = clamp(Rect(win0.x + dx, win0.y + dy, win0.w, win0.h), work)
                self.win.move(moved.x, moved.y)
                self.orb = clamp(Rect(orb0.x + moved.x - win0.x, orb0.y + moved.y - win0.y, COLLAPSED, COLLAPSED), work)
            elif kind == "drag-end":
                self.drag_from = None
                save_place(state_file(), self.orb.x, self.orb.y)

        def on_permission(self, _view, request):
            # The microphone only, and only for the kit's own page. Everything else (camera, location, ...) is refused.
            ok = (
                isinstance(request, WebKit2.UserMediaPermissionRequest)
                and request.get_property("is-for-audio-device")
                and not request.get_property("is-for-video-device")
                and same_origin(self.view.get_uri(), self.url)
            )
            request.allow() if ok else request.deny()
            return True

        def on_policy(self, _view, decision, kind):
            # The window shows the kit and nothing else: other links open in the normal browser.
            if kind != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                return False
            uri = decision.get_navigation_action().get_request().get_uri()
            if same_origin(uri, self.url) or uri.startswith(("about:", "data:")):
                return False
            decision.ignore()
            if uri.startswith(("http://", "https://")):
                Gio.AppInfo.launch_default_for_uri(uri, None)
            return True

        def on_load_failed(self, view, _event, uri, _error):
            # The kit isn't running (yet): a grey orb, and another try every few seconds.
            if not same_origin(uri, self.url):
                return False
            self.is_open = False
            self.apply(self.orb)
            view.load_html(OFFLINE, None)
            if not self.retry:
                self.retry = GLib.timeout_add_seconds(RETRY_S, self.reload)
            return True

        def reload(self):
            self.retry = 0
            self.view.load_uri(self.url)
            return False

    return Bubble().run([sys.argv[0], *argv])


if __name__ == "__main__":
    sys.exit(main())
