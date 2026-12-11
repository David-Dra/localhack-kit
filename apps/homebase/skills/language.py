"""Language skill: translate, explain an official letter simply, summarize, rewrite in a tone, detect the language.

A `source` is an email id (sandbox/mail/<id>.eml), a document path under sandbox/docs/, or the text itself.
Every model call goes through kit/llm.py with the profile's chat role; prompts live in apps/homebase/prompts/.
A source's text goes to the model as an untrusted block (skills/_trust.py); a flagged one puts the warning line on top
of the answer. rewrite's tone defaults to the user's reply_tone preference (skills/prefs.py).
"""

from __future__ import annotations

import email
import importlib.util
import re
from email import policy
from pathlib import Path

from kit import llm
from kit.prompts import render

GROUP = "language"
APP_DIR = Path(__file__).resolve().parents[1]
SANDBOX = APP_DIR / "sandbox"
MAX_CHARS = 12000
LENGTHS = ("short", "medium", "long")
TONES = ("polite", "firm", "short", "formal")

_cfg = None


def _sibling(stem: str):
    """Another file in skills/, loaded by path (the skills folder is not a package)."""
    path = Path(__file__).with_name(f"{stem}.py")
    spec = importlib.util.spec_from_file_location(f"kit_homebase_{stem.strip('_')}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


trust, prefs = _sibling("_trust"), _sibling("prefs")


def _config():
    global _cfg
    if _cfg is None:
        from kit.config import load_config

        _cfg = load_config()
    return _cfg


def _read_email(path: Path) -> str:
    msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body is not None else ""
    head = f"From: {msg.get('From', '')}\nSubject: {msg.get('Subject', '')}\nDate: {msg.get('Date', '')}"
    return f"{head}\n\n{text}"


def _inside(base: Path, rel: str) -> Path | None:
    try:
        path = (base / rel).resolve()
    except (OSError, ValueError):
        return None
    if path.is_relative_to(base.resolve()) and path.is_file():
        return path
    return None


def _source(source: str) -> tuple[str, str]:
    """(the text a source names, where it came from: 'mail <id>', 'document docs/…' or 'text given to the tool')."""
    s = str(source or "").strip()
    if not s:
        raise ValueError("give an email id, a document path under docs/, or the text itself")
    if len(s) < 200 and "\n" not in s:
        mail = SANDBOX / "mail"
        stem = s.removesuffix(".eml")
        if re.fullmatch(r"[\w.-]+", stem) and (p := _inside(mail, f"{stem}.eml")):
            return _read_email(p)[:MAX_CHARS], f"mail {stem}"
        rel = s.removeprefix("docs/").removeprefix("sandbox/docs/")
        if p := _inside(SANDBOX / "docs", rel):
            return p.read_text(encoding="utf-8", errors="replace")[:MAX_CHARS], f"document docs/{rel}"
    return s[:MAX_CHARS], "text given to the tool"


def load_source(source: str) -> str:
    """The text a source names: an email id, a document under sandbox/docs/, or the text itself."""
    return _source(source)[0]


def _ask(prompt: str, **vars) -> str:
    text = render(APP_DIR, prompt, **vars)
    r = llm.chat(_config(), [{"role": "user", "content": text}], role="chat")
    return r.text.strip()


def _ask_about(prompt: str, source: str, **vars) -> str:
    """Run a prompt on a source's text as an untrusted block; a flagged text puts the warning above the answer."""
    block, warn = trust.mark(*_source(source))
    answer = _ask(prompt, input=block, **vars)
    return f"{warn}\n{answer}" if warn else answer


def translate(source: str, to_language: str) -> str:
    """Translate an email, a document or a piece of text into another language.

    Args:
        source: an email id (e.g. 'tax-office-2'), a document path under docs/, or the text itself
        to_language: the language to translate into, e.g. 'English', 'German', 'Turkish'
    """
    target = str(to_language or "").strip()
    if not target or len(target) > 40:
        raise ValueError("give the target language by name, e.g. 'English'")
    return _ask_about("_translate", source, language=target)


def explain_simply(source: str) -> str:
    """Explain an official letter in plain words: what it is about, what you must do, and by when.

    Args:
        source: an email id, a document path under docs/, or the letter's text
    """
    return _ask_about("_explain", source)


def summarize(source: str, length: str = "short") -> str:
    """Summarize an email, a document or a piece of text.

    Args:
        source: an email id, a document path under docs/, or the text itself
        length: 'short' (2-3 sentences), 'medium' (a paragraph) or 'long' (a bullet list of all key points)
    """
    size = str(length or "short").strip().lower()
    if size not in LENGTHS:
        raise ValueError(f"length must be one of {', '.join(LENGTHS)}")
    return _ask_about("_summarize", source, length=size)


def rewrite(text: str, tone: str = "") -> str:
    """Rewrite a text (e.g. a reply draft) in another tone, keeping its meaning and language.

    Args:
        text: the text to rewrite
        tone: 'polite', 'firm', 'short' or 'formal'; '' for the user's reply_tone preference (else polite)
    """
    body = str(text or "").strip()
    if not body:
        raise ValueError("give the text to rewrite")
    saved = prefs.load(SANDBOX).get("reply_tone", "")
    t = str(tone or (saved if saved in TONES else "") or "polite").strip().lower()
    if t not in TONES:
        raise ValueError(f"tone must be one of {', '.join(TONES)}")
    return _ask("_rewrite", input=body[:MAX_CHARS], tone=t)


# Common short words per language; the language with the most hits wins. No model call.
_STOPWORDS = {
    "English": "the and is are of to in that it you for with this be on not have was your we".split(),
    "German": "der die das und ist nicht ich sie es zu den mit sich ein eine auf für von dem wir ihr bitte".split(),
    "French": "le la les et est des une un que pour pas vous nous dans sur avec ce qui sont au".split(),
    "Spanish": "el la los las y es de que en un una por para con no se su usted del al".split(),
    "Italian": "il lo la gli le e è di che non un una per con sono del della si al".split(),
    "Dutch": "de het een en is van dat niet ik je u met voor op zijn wij aan".split(),
    "Portuguese": "o a os as e é de que não um uma para com por se do da em você".split(),
    "Turkish": "ve bir bu da de için ile ne çok olarak gibi daha sonra ama değil".split(),
    "Polish": "i w nie na się że jest z do to jak ale co tak po od".split(),
}
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def detect_language(text: str) -> str:
    """Guess which language a text is written in (fast, no model).

    Args:
        text: the text to check
    """
    words = [w.lower() for w in _WORD.findall(str(text or ""))]
    if not words:
        raise ValueError("give some text with words in it")
    counts = {lang: sum(w in stop for w in words) for lang, stop in _STOPWORDS.items()}
    lang, hits = max(counts.items(), key=lambda kv: kv[1])
    if hits == 0:
        return "unknown (no common words of a known language found)"
    share = round(100 * hits / len(words))
    return f"{lang} ({hits} common words, {share}% of {len(words)})"


TOOLS = [translate, explain_simply, summarize, rewrite, detect_language]
RISK: dict[str, str] = {}  # every tool only reads and answers
