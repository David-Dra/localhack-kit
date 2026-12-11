"""Kit's desktop bubble: desktop/bubble.py (the GTK window, geometry tested here without GTK) and web/bubble.html."""

import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("desktop_bubble", ROOT / "desktop" / "bubble.py")
bubble = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bubble  # dataclasses look their module up there
spec.loader.exec_module(bubble)
Rect = bubble.Rect
WORK = Rect(0, 32, 1920, 1048)  # a 1080p screen under GNOME's top bar
C = bubble.COLLAPSED


def test_first_place_is_the_bottom_right_corner():
    r = bubble.home(WORK)
    assert (r.x + r.w, r.y + r.h) == (1920 - bubble.MARGIN, 1080 - bubble.MARGIN)


def test_opening_keeps_the_orb_where_it_is():
    orb = bubble.home(WORK)
    win, fx, fy = bubble.opened(orb, WORK)
    assert (fx, fy) == (False, False)
    assert (win.w, win.h) == bubble.OPEN_SIZE
    assert (win.x + win.w, win.y + win.h) == (orb.x + orb.w, orb.y + orb.h)  # same bottom-right corner


@pytest.mark.parametrize(
    ("orb", "flips", "corner"),
    [
        (Rect(16, 900, C, C), (True, False), "bottom-left"),  # near the left edge: the panel opens to the right
        (Rect(1700, 60, C, C), (False, True), "top-right"),  # near the top: it opens downwards
        (Rect(16, 60, C, C), (True, True), "top-left"),
    ],
)
def test_opening_near_an_edge_grows_towards_the_middle(orb, flips, corner):
    win, fx, fy = bubble.opened(orb, WORK)
    assert (fx, fy) == flips
    x = win.x if fx else win.x + win.w - orb.w
    y = win.y if fy else win.y + win.h - orb.h
    assert (x, y) == (orb.x, orb.y), corner
    assert bubble.clamp(win, WORK) == win


def test_a_small_screen_shrinks_the_open_window():
    work = Rect(0, 0, 400, 600)
    win, _, _ = bubble.opened(bubble.home(work), work)
    assert win.w <= 400 and win.h <= 600 and bubble.clamp(win, work) == win


def test_clamp_keeps_a_dragged_window_on_screen():
    assert bubble.clamp(Rect(-50, 5000, C, C), WORK) == Rect(0, 1080 - C, C, C)


def test_page_url_marks_the_shell_and_the_app():
    assert bubble.page_url("http://127.0.0.1:8000/bubble.html", None) == "http://127.0.0.1:8000/bubble.html?shell=1"
    assert bubble.page_url("http://h:1/bubble.html?demo=1", "vault").endswith("?demo=1&shell=1&app=vault")


@pytest.mark.parametrize(
    ("uri", "ok"),
    [
        ("http://127.0.0.1:8000/bubble.html?shell=1", True),
        ("http://127.0.0.1:8000/api/x", True),
        ("http://127.0.0.1:9000/", False),
        ("https://127.0.0.1:8000/", False),
        ("http://evil.example/bubble.html", False),
        (None, False),
    ],
)
def test_only_the_kit_counts_as_the_kit(uri, ok):
    assert bubble.same_origin(uri, bubble.DEFAULT_URL) is ok


def test_place_is_saved_and_a_broken_file_is_ignored(tmp_path):
    f = tmp_path / "kit-bubble" / "state.json"
    assert bubble.load_place(f) is None
    bubble.save_place(f, 10, 20)
    assert bubble.load_place(f) == (10, 20)
    f.write_text("{nope", encoding="utf-8")
    assert bubble.load_place(f) is None


def test_args():
    assert bubble.parse_args(["--toggle"]).toggle
    with pytest.raises(SystemExit):
        bubble.parse_args(["--toggle", "--quit"])


def test_page_and_shell_speak_the_same_messages():
    js = (ROOT / "web" / "bubble.js").read_text(encoding="utf-8")
    py = (ROOT / "desktop" / "bubble.py").read_text(encoding="utf-8")
    sent = set(re.findall(r'post\(\{ type: "([a-z-]+)"', js)) - {"ready"}
    handled = set(re.findall(r'kind == "([a-z-]+)"', py))
    assert sent == handled == {"open", "closed", "drag-start", "drag", "drag-end"}
    for call in re.findall(r"kitBubble\.([a-z]+)\(", py):  # what the shell calls on the page exists there
        assert f"{call}: " in js, call


def test_the_page_uses_the_kit_api_and_the_theme_tokens():
    html = (ROOT / "web" / "bubble.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "bubble.js").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="themes.css">' in html and '<script src="bubble.js"></script>' in html
    for route in ("/run", "/transcribe", "/speak", "/api/health"):
        assert route in js
    assert not re.search(r"https?://(?!127\.0\.0\.1)", html + js), "no outside URLs: everything stays on this machine"


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_install_script_parses_and_has_help():
    script = ROOT / "desktop" / "install.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    out = subprocess.run(["bash", str(script), "--help"], capture_output=True, text=True, check=True).stdout
    assert "--shortcut" in out and "--autostart" in out
