"""The pages share web/common.js (⌘K palette, shortcuts, Lemonade status): every page must load it first."""

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
PAGES = [
    "homebase.html",
    "index.html",
    "playground.html",
    "performance.html",
    "settings.html",
    "bench.html",
    "explorer.html",
]


@pytest.mark.parametrize("page", PAGES)
def test_every_page_loads_common_js_before_its_own_script(page):
    html = (WEB / page).read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="([^"]+)"', html)
    assert scripts and scripts[0] == "common.js", f"{page}: {scripts}"
    helpers = {"run.js", "handsfree.js", "diagrams.js", "barcode.js"}  # shared pieces (▶ Run, 👂, diagrams, 🔳)
    if page == "homebase.html":
        helpers |= {"handpicked.js", "router-views.js"}  # model finder and router views live in the workspace
    assert len(scripts) >= 2 and set(scripts[1:-1]) <= helpers, f"{page}: common.js, helpers, own script: {scripts}"
    assert 'class="topbar"' in html and 'class="links"' in html, f"{page}: common.js adds to .topbar .links"
    assert 'id="theme-toggle"' in html


def test_hand_picked_is_a_single_product_workspace():
    html = (WEB / "homebase.html").read_text(encoding="utf-8")
    for feature in (
        'id="ask-form"',
        'id="add-file"',
        'id="mic"',
        'id="panel-waiting"',
        'id="panel-made"',
        'id="panel-activity"',
        'id="panel-tools"',
        'id="run"',
    ):
        assert feature in html, f"Hand Picked is missing {feature}"
    for page in ("index.html", "playground.html", "performance.html", "settings.html", "bench.html", "explorer.html"):
        assert f'href="{page}"' not in html, f"Hand Picked still sends users to {page}"


def test_the_router_shows_one_route_four_ways_with_line_icons_and_a_reason():
    html = (WEB / "homebase.html").read_text(encoding="utf-8")
    js = (WEB / "router-views.js").read_text(encoding="utf-8")
    assert 'id="router-views"' in html and 'id="router-run"' in html
    for view in ("viewFlow", "viewSteps", "viewMap", "viewShort"):
        assert view in js
    assert 'stroke: "currentColor"' in js and 'fill: "none"' in js, "monochrome line icons"
    for rule in ("photos-to-vision", "medical-to-medgemma", "hard-to-reasoning", "default"):
        assert f'"{rule}"' in js or f"{rule}:" in js, f"no short reason for the router rule {rule}"
    groups = sorted(p.stem for p in (WEB.parent / "apps/homebase/skills").glob("*.py") if not p.stem.startswith("_"))
    for g in groups:
        assert f"{g}:" in js, f"skill group {g} has no icon"


def test_no_localhack_name_in_what_users_see():
    for page in WEB.glob("*.html"):
        assert "localhack" not in page.read_text(encoding="utf-8").lower(), page.name
    assert "localhack" not in (WEB / "manifest.webmanifest").read_text(encoding="utf-8").lower()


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


# ---------- theme tokens (web/themes.css) and the stylesheet built on them (docs/design-guide.md) ----------
TOKENS = (
    "canvas surface raised raised-hi line line-hi line-x fg-strong fg fg-2 muted faint brand brand-solid brand-fg "
    "brand-fg-hi on-brand accent accent-hi accent-fg accent-fg-hi on-accent ring success warn danger"
).split()


def _theme_blocks() -> dict[str, set[str]]:
    css = (WEB / "themes.css").read_text(encoding="utf-8")
    blocks = {}
    for sel, body in re.findall(r"^([^\n{]*\[data-theme=\"[a-z]+\"\][^\n{]*)\{([^}]*)\}", css, re.M):
        if "--canvas" in body:
            name = re.search(r'\[data-theme="([a-z]+)"\]', sel).group(1)
            blocks[name] = set(re.findall(r"--([a-z0-9-]+):", body))
    return blocks


def test_every_theme_defines_every_token_and_default_is_the_root():
    blocks = _theme_blocks()
    assert {"default", "light", "dark", "oled", "contrast"} <= set(blocks)
    for name, names in blocks.items():
        assert names == set(TOKENS), f"{name}: missing {set(TOKENS) - names}, extra {names - set(TOKENS)}"
    css = (WEB / "themes.css").read_text(encoding="utf-8")
    assert ':root, [data-theme="default"] {' in css


def test_the_theme_list_matches_the_themes():
    js = (WEB / "common.js").read_text(encoding="utf-8")
    start = js.index("const THEMES")
    listed = set(re.findall(r'\["([a-z]+)", "[^"]+"\]', js[start : js.index("];", start)]))
    assert listed == set(_theme_blocks())


def _web_sources():
    return [p for p in WEB.iterdir() if p.suffix in {".html", ".js", ".css"}]


def test_every_css_variable_used_is_defined():
    """A var(--x) without a fallback must be a theme token or one of style.css's own (--font-sans, --mono, --radius)."""
    style = (WEB / "style.css").read_text(encoding="utf-8")
    defined = set(TOKENS) | set(re.findall(r"^\s*--([a-z0-9-]+):", style, re.M))
    for path in _web_sources():
        used = set(re.findall(r"var\(--([a-z0-9-]+)\)", path.read_text(encoding="utf-8")))  # no fallback given
        assert used <= defined, f"{path.name}: {used - defined}"


def test_the_old_palette_is_gone():
    old = re.compile(r"--(bg|text|border|accent-soft|warn-soft|danger-soft|ok|shadow|chart|accent-text)\b")
    for path in _web_sources():
        assert not old.search(path.read_text(encoding="utf-8")), path.name


def test_style_css_imports_the_themes_first_and_draws_no_shadows_or_gradients():
    style = (WEB / "style.css").read_text(encoding="utf-8")
    code = re.sub(r"/\*.*?\*/", "", style, flags=re.S)
    assert code.lstrip().startswith('@import "themes.css";')
    assert "box-shadow" not in code
    assert [g for g in re.findall(r"[a-z-]*gradient\(", code)] == ["conic-gradient("]  # the cut-out's checkerboard
    assert 'font-family: "Plus Jakarta Sans Variable"' in code and "--font-sans:" in code
    for page in PAGES:
        html = re.sub(r"/\*.*?\*/", "", (WEB / page).read_text(encoding="utf-8"), flags=re.S)
        assert "box-shadow" not in html and "gradient(" not in html, page


def test_the_input_card_fits_a_phone():
    # At 360-390 px the action row (Tools, wake word, 👂, 🎙, Send) once made every app page scroll sideways.
    code = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)
    rule = lambda sel: re.search(r"(?m)^" + re.escape(sel) + r"\s*\{([^}]*)\}", code).group(1)  # noqa: E731
    assert "grid-template-columns: minmax(0, 1fr)" in rule(".input-card")
    assert "flex-wrap: wrap" in rule(".row") and "flex-wrap: wrap" in rule(".actions")
    assert "flex-shrink: 0" not in rule(".actions")
    assert "min-width: 0" in rule(".pick select")
