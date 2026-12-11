"""Homebase notes skill: markdown notes in sandbox/notes/, one file per note.

A note file looks like:  '# Title' / 'tags: a, b' / blank line / body.
File names are slugs of the title, so every path stays inside the sandbox.
"""

from __future__ import annotations

import re
from pathlib import Path

GROUP = "notes"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"
SNIPPET = 80
_ACTION = re.compile(r"^\s*(?:[-*]\s*)?(todo\s*:|remind me\b)\s*(.*)$", re.IGNORECASE)


def _dir(name: str) -> Path:
    path = SANDBOX / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
    if not slug:
        raise ValueError("a note needs a title with letters or digits")
    return slug


def _tags(tags: str) -> list[str]:
    return [t.strip().lstrip("#").lower() for t in tags.split(",") if t.strip().lstrip("#")]


def _parse(path: Path) -> tuple[str, list[str], str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    title = lines[0].removeprefix("# ").strip() if lines else path.stem
    tags = _tags(lines[1].removeprefix("tags:")) if len(lines) > 1 and lines[1].startswith("tags:") else []
    return title, tags, "\n".join(lines[3:]).strip()


def _notes() -> list[Path]:
    return sorted(_dir("notes").glob("*.md"))


def write_note(title: str, text: str, tags: str = "") -> str:
    """Save a markdown note (replaces a note with the same title).

    Args:
        title: short title of the note
        text: the note body in markdown
        tags: comma-separated tags, e.g. "work, ideas"
    """
    path = _dir("notes") / f"{_slug(title)}.md"
    path.write_text(f"# {title.strip()}\ntags: {', '.join(_tags(tags))}\n\n{text.strip()}\n", encoding="utf-8")
    return f"saved note '{title.strip()}' as notes/{path.name}"


def append_to_note(title: str, text: str) -> str:
    """Add text to the end of an existing note.

    Args:
        title: title of the note to extend
        text: markdown text to append
    """
    path = _dir("notes") / f"{_slug(title)}.md"
    if not path.exists():
        raise ValueError(f"no note titled '{title}'; use write_note to create it")
    body = path.read_text(encoding="utf-8").rstrip("\n")
    path.write_text(f"{body}\n\n{text.strip()}\n", encoding="utf-8")
    return f"appended to notes/{path.name}"


def list_notes() -> str:
    """List all notes with their tags."""
    rows = []
    for path in _notes():
        title, tags, _ = _parse(path)
        rows.append(f"- {title}" + (f" [{', '.join(tags)}]" if tags else ""))
    return "\n".join(rows) or "no notes yet"


def find_notes(query: str = "", tag: str = "") -> str:
    """Find notes whose title or text contains a word, or that carry a tag.

    Args:
        query: words to search for (case-insensitive)
        tag: only notes with this tag
    """
    if not query.strip() and not tag.strip():
        raise ValueError("give a query or a tag")
    want = tag.strip().lstrip("#").lower()
    q = query.strip().lower()
    hits = []
    for path in _notes():
        title, tags, body = _parse(path)
        if want and want not in tags:
            continue
        hay = f"{title}\n{body}"
        idx = hay.lower().find(q) if q else 0
        if idx < 0:
            continue
        start = max(0, idx - SNIPPET // 2)
        snippet = " ".join(hay[start : start + SNIPPET].split())
        hits.append(f"- {title}: ...{snippet}...")
    return "\n".join(hits) or "no matching notes"


def note_from_transcript(text: str) -> str:
    """Turn a voice transcript into a note: title from the first sentence, 'todo:'/'remind me' lines as actions.

    Args:
        text: the transcript text
    """
    text = text.strip()
    if not text:
        raise ValueError("the transcript is empty")
    first = re.split(r"(?<=[.!?])\s|\n", text, maxsplit=1)[0].strip().rstrip(".!?")
    title = " ".join(first.split()[:8]) or "Transcript"
    actions = []
    for line in re.split(r"\n|(?<=[.!?])\s+", text):
        m = _ACTION.match(line)
        if m:
            item = m.group(2).strip().rstrip(".")
            if m.group(1).lower().startswith("remind"):
                item = f"remind me {item}"
            actions.append(f"- [ ] {item}")
    body = text + ("\n\n## Actions\n" + "\n".join(actions) if actions else "")
    result = write_note(title, body, "transcript")
    return f"{result} with {len(actions)} action(s)"


def export_notes(tag: str = "") -> str:
    """Combine notes (all, or those with a tag) into one markdown file in sandbox/out/.

    Args:
        tag: only export notes with this tag; empty exports all notes
    """
    want = tag.strip().lstrip("#").lower()
    parts = []
    for path in _notes():
        title, tags, body = _parse(path)
        if not want or want in tags:
            parts.append(f"## {title}\n\n{body}\n")
    if not parts:
        return "no notes to export"
    out = _dir("out") / f"notes-{_slug(want) if want else 'all'}.md"
    heading = f"# Notes tagged {want}" if want else "# Notes"
    out.write_text(heading + "\n\n" + "\n".join(parts), encoding="utf-8")
    return f"exported {len(parts)} note(s) to out/{out.name}"


TOOLS = [write_note, find_notes, append_to_note, list_notes, note_from_transcript, export_notes]
RISK = {
    "write_note": "prepare",
    "append_to_note": "prepare",
    "note_from_transcript": "prepare",
    "export_notes": "prepare",
}
