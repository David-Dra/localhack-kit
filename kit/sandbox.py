"""An app's sandbox: apps/<name>/sandbox/, the only folder its tools may write to.

The agent capability snapshots it before and after a run, so the page can link every file the run created or
changed. GET /api/apps/<name>/files/<path> serves those files through `resolve`, which never leaves the sandbox.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from kit.apps import AppSpec

MAX_FILES = 5000  # a snapshot is a directory walk on every agent run; stop before it gets slow

Snapshot = dict[str, tuple[int, int]]  # relative posix path -> (mtime_ns, size)


def folder(app: AppSpec) -> Path:
    return Path(app.dir) / "sandbox"


def snapshot(app: AppSpec) -> Snapshot:
    root = folder(app)
    if not root.is_dir():
        return {}
    out: Snapshot = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) or not p.is_file():
            continue
        st = p.stat()
        out[rel.as_posix()] = (st.st_mtime_ns, st.st_size)
        if len(out) >= MAX_FILES:
            break
    return out


def url(app: AppSpec, rel: str) -> str:
    return f"/api/apps/{quote(app.name)}/files/{quote(rel)}"


def changed(app: AppSpec, before: Snapshot) -> list[dict]:
    """Files that are new or different since `before`, sorted by path."""
    after = snapshot(app)
    return [
        {
            "path": rel,
            "status": "created" if rel not in before else "changed",
            "size": stat[1],
            "url": url(app, rel),
        }
        for rel, stat in sorted(after.items())
        if before.get(rel) != stat
    ]


def resolve(app: AppSpec, rel: str) -> Path:
    """The file at `rel` inside the sandbox. Anything else (missing, a folder, outside via .. or a symlink) is
    FileNotFoundError, which the server turns into a 404."""
    root = folder(app).resolve()
    full = (root / rel).resolve()
    hidden = any(part.startswith(".") for part in full.relative_to(root).parts) if root in full.parents else True
    if hidden or not full.is_file():  # hidden: outside, or app state like the vault's .vault/ index
        raise FileNotFoundError(f"no file '{rel}' in {app.name}'s sandbox")
    return full
