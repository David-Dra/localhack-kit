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


def test_common_js_lists_every_page():
    js = (WEB / "common.js").read_text(encoding="utf-8")
    for page in PAGES:
        assert f'href: "{page}"' in js
