"""The pages share web/common.js (⌘K palette, shortcuts, Lemonade status): every page must load it first."""

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
PAGES = ["index.html", "playground.html", "performance.html", "settings.html", "bench.html"]


@pytest.mark.parametrize("page", PAGES)
def test_every_page_loads_common_js_before_its_own_script(page):
    html = (WEB / page).read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="([^"]+)"', html)
    assert scripts and scripts[0] == "common.js", f"{page}: {scripts}"
    helpers = {"run.js", "handsfree.js", "diagrams.js", "barcode.js"}  # shared pieces (▶ Run, 👂, diagrams, 🔳)
    assert len(scripts) >= 2 and set(scripts[1:-1]) <= helpers, f"{page}: common.js, helpers, own script: {scripts}"
    assert 'class="topbar"' in html and 'class="links"' in html, f"{page}: common.js adds to .topbar .links"
    assert 'id="theme-toggle"' in html


@pytest.mark.parametrize("page", PAGES)
def test_every_page_links_the_others(page):
    html = (WEB / page).read_text(encoding="utf-8")
    for other in PAGES:
        if other not in (page, "index.html"):
            assert f'href="{other}"' in html, f"{page} has no link to {other}"


def test_the_app_manifest_is_valid_and_its_icons_exist():
    """Installs like an app on a phone (LAN mode): name, standalone, start_url inside the scope, PNGs at 192 and 512
    whose real size matches what the manifest says, and a maskable one."""
    import json

    from PIL import Image

    m = json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert m["name"] and m["short_name"] and m["display"] == "standalone"
    assert m["start_url"] == "/" and m["scope"] == "/" and "token" not in json.dumps(m)
    sizes = set()
    for icon in m["icons"]:
        path = WEB / icon["src"]
        assert path.is_file(), icon["src"]
        if icon["type"] == "image/png":
            w, h = Image.open(path).size
            assert icon["sizes"] == f"{w}x{h}", icon
            sizes.add(w)
    assert {192, 512} <= sizes and any(i["purpose"] == "maskable" for i in m["icons"])
    assert Image.open(WEB / "icons" / "apple-touch-icon.png").size == (180, 180)


def test_the_public_paths_are_the_manifest_and_its_icons():
    from kit.access import PUBLIC

    for path in PUBLIC:
        assert (WEB / path.lstrip("/")).is_file(), path


@pytest.mark.parametrize("page", PAGES)
def test_every_page_links_the_manifest_and_icons(page):
    html = (WEB / page).read_text(encoding="utf-8")
    for tag in (
        'rel="manifest" href="manifest.webmanifest"',
        'rel="icon" href="icons/icon.svg"',
        'rel="apple-touch-icon" href="icons/apple-touch-icon.png"',
        'name="theme-color"',
    ):
        assert tag in html, f"{page}: {tag}"


def test_no_service_worker_so_no_answers_or_tokens_are_cached():
    for js in WEB.glob("*.js"):
        assert "serviceWorker" not in js.read_text(encoding="utf-8"), js.name


def test_screen_frame_stops_sharing_right_after_one_frame():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    grab = js[js.index("async function grabScreen") :]
    grab = grab[: grab.index("\n}\n")]
    assert "getDisplayMedia({ video: true, audio: false })" in grab
    assert "finally {\n    stream.getTracks().forEach((t) => t.stop());" in grab


def test_common_js_lists_every_page():
    js = (WEB / "common.js").read_text(encoding="utf-8")
    for page in PAGES:
        assert f'href: "{page}"' in js
