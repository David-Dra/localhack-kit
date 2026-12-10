"""web-agent tools: a real browser (Google Chrome, headless) the model drives with a fixed set of actions.

Everything runs in kit/browser.py: Chrome behind the kit's fence proxy (public HTTPS sites only, never this machine
or your network), page text marked untrusted, no downloads. Needs `python -m kit --online`.
Screenshots land in apps/web-agent/sandbox/.
"""

from __future__ import annotations

from pathlib import Path

from kit import browser

SHOTS = Path(__file__).resolve().parent / "sandbox"


def open_page(url: str) -> str:
    """Open a web page in the browser and return its text and the numbered elements you can click or type into.

    Args:
        url: the address, e.g. 'https://en.wikipedia.org/wiki/Amsterdam' or 'duckduckgo.com'
    """
    return browser.open_page(url, SHOTS)


def read_page() -> str:
    """Read the page that is open now again: its text and the current numbered elements."""
    return browser.session(SHOTS).act("read")


def click(number: int) -> str:
    """Click a link or button on the open page and return the page after the click.

    Args:
        number: the element's number from the list, e.g. 3 for [3]
    """
    return browser.session(SHOTS).act("click", number)


def type_text(number: int, text: str, submit: bool = False) -> str:
    """Type text into a field on the open page (it replaces what was there) and return the page.

    Args:
        number: the field's number from the list, e.g. 2 for [2]
        text: what to type
        submit: true to press Enter afterwards, e.g. to run a search
    """
    return browser.session(SHOTS).act("type", number, text, submit)


def go_back() -> str:
    """Go back to the previous page and return it."""
    return browser.session(SHOTS).act("back")


def screenshot() -> str:
    """Save a picture of what the browser shows now (into the app's sandbox folder) and return the file name."""
    name = browser.session(SHOTS).act("screenshot")
    return f"saved {name} in apps/web-agent/sandbox/"


TOOLS = [open_page, read_page, click, type_text, go_back, screenshot]
