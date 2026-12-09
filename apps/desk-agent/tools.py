"""desk-agent tools: plain typed functions with docstrings; the docstring is what the model reads.

Every path goes through safe_path(), so the agent can only touch files inside apps/desk-agent/sandbox/.
Raise ValueError with a helpful message on bad input: the agent loop sends it back to the model as "error: ...".
"""

from __future__ import annotations

import shutil
from pathlib import Path

SANDBOX = Path(__file__).resolve().parent / "sandbox"
MAX_READ_CHARS = 20_000


def safe_path(p: str) -> Path:
    """Resolve p inside the sandbox (following symlinks and ..), or raise ValueError."""
    root = SANDBOX.resolve()
    if Path(p).is_absolute():
        raise ValueError(f"absolute paths are not allowed ({p}); use a path inside the sandbox like 'notes/todo.txt'")
    full = (root / p).resolve()
    if full != root and root not in full.parents:
        raise ValueError(f"'{p}' is outside the sandbox; only files inside the sandbox can be used")
    return full


def _rel(path: Path) -> str:
    return path.relative_to(SANDBOX.resolve()).as_posix() or "."


def list_files(path: str = ".") -> str:
    """List the files and folders in a sandbox folder. Folders end with '/'.

    Args:
        path: folder inside the sandbox, '.' for the top level
    """
    folder = safe_path(path)
    if not folder.is_dir():
        raise ValueError(f"'{path}' is not a folder")
    entries = sorted(folder.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
    lines = [
        f"{_rel(e)}/" if e.is_dir() else f"{_rel(e)} ({e.stat().st_size} bytes)"
        for e in entries
        if not e.name.startswith(".")
    ]
    return "\n".join(lines) or "(empty folder)"


def read_file(path: str) -> str:
    """Read a text file from the sandbox (first 20 kB).

    Args:
        path: file inside the sandbox, e.g. 'notes/meeting.txt'
    """
    file = safe_path(path)
    if not file.is_file():
        raise ValueError(f"'{path}' is not a file")
    text = file.read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_READ_CHARS:
        return (
            text[:MAX_READ_CHARS]
            + f"\n[truncated: file has {len(text)} characters, showing the first {MAX_READ_CHARS}]"
        )
    return text


def write_file(path: str, content: str) -> str:
    """Create or overwrite a text file in the sandbox. Missing folders are created.

    Args:
        path: file inside the sandbox, e.g. 'todo.md'
        content: the full text to write
    """
    file = safe_path(path)
    if file.is_dir():
        raise ValueError(f"'{path}' is a folder")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content, encoding="utf-8")
    return f"wrote {len(content)} characters to {_rel(file)}"


def move_file(src: str, dst: str) -> str:
    """Move or rename a file inside the sandbox. If dst is a folder (or ends with '/'), the file goes into it.

    Args:
        src: the file to move, e.g. 'photo.jpg'
        dst: the new path or target folder, e.g. 'images/'
    """
    source = safe_path(src)
    if not source.exists():
        raise ValueError(f"'{src}' does not exist")
    target = safe_path(dst)
    if dst.endswith("/") or target.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        target = safe_path(f"{_rel(target)}/{source.name}")
    if target.exists():
        raise ValueError(f"'{_rel(target)}' already exists; choose another name")
    target.parent.mkdir(parents=True, exist_ok=True)
    moved_from = _rel(source)
    shutil.move(str(source), str(target))
    return f"moved {moved_from} -> {_rel(target)}"


TOOLS = [list_files, read_file, write_file, move_file]
