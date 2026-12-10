#!/usr/bin/env python3
"""Agent guard: blocks agent actions that caused real damage before, and says the safe way. Works with any harness.

Rules (each one came from a real incident, see docs/lessons.md):
- tests piped (`| tail`) or `;`-chained into `git commit`: the pipe hides the exit code, so it commits on red;
- `git add -A` / `git add .` / `git commit -a`: sweeps in teammates' uncommitted work;
- `sed -i` / `perl -i`, Python replace-and-write, `>>` into code: mangled `\\n` and backslashes;
- printing or grepping `.env` files: tokens leaked into chats;
- a Write that turns a CRLF file into LF: a whole-file diff.

Contract, for any agent harness that can run a command before a tool call (a pre-exec hook):
- `python tools/guard.py --command "<shell command>"`: checks one shell command;
- or JSON on stdin: `{"command": "...", "cwd": "..."}`, or a tool event shaped
  `{"tool_name": "Bash|PowerShell|Read|Grep|Write", "tool_input": {...}, "cwd": "..."}`.
On a block it prints the reason to stderr and exits 2 (harnesses show that to the agent). Anything it can't parse
passes (exit 0): a broken guard must never stop work. Wired up so far: `.claude/settings.json` (a PreToolUse hook).
Stdlib only, Python 3.9+ (macOS's system python3), run through tools/py.sh so it works on Mac and Windows.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

CODE_EXT = {
    ".py",
    ".js",
    ".mjs",
    ".ts",
    ".css",
    ".html",
    ".sh",
    ".ps1",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".cfg",
    ".ini",
}
TEST_RUNNER = re.compile(r"\b(pytest|test_\w+\.sh|kit\.smoke|ruff)\b")
SINGLE_PIPE = re.compile(r"(?<!\|)\|(?!\|)")
SEPARATORS = {"&&", "||", ";", "|", "&", "|&", ";;", "(", ")"}
WRAPPERS = {"sudo", "command", "exec", "time", "nohup", "env", "builtin"}
READERS = {
    "cat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "ag", "ack", "bat", "nl", "strings", "xxd",
    "od", "hexdump", "base64", "sed", "awk", "sort", "uniq", "cut", "diff", "type", "gc", "get-content",
    "select-string", "sls",
}  # fmt: skip
ENV_OK_SUFFIXES = {"example", "sample", "template", "dist"}
PYTHON = re.compile(r"^(py|python(\d+(\.\d+)?)?)(\.exe)?$")
HEREDOC = re.compile(r"(?<!<)<<-?(?!<)\s*(['\"]?)([A-Za-z_]\w*)\1")

MSG_COMMIT_ON_RED = (
    "run tests as their own command, read the result, then commit in a separate command. "
    "A pipe (`pytest | tail`) or `;` before `git commit` hides a failing exit code, so it commits on red."
)
MSG_SWEEP = (
    "stage files by name (`git add kit/llm.py tests/test_llm.py`). `git add -A` / `git add .` / `git commit -a` "
    "sweep in teammates' uncommitted work."
)
MSG_EDIT = "use the Edit tool to change code. {what} has mangled `\\n` and backslashes before."
MSG_ENV = (
    "don't print or search .env files: the tokens end up in the chat. Variable names are in .env.example; "
    "code reads values with os.environ."
)
MSG_GREP_ENV = 'this Grep covers the repo root and could print .env secrets. Add glob "!**/*.env" or narrow the path.'
MSG_CRLF = (
    "{path} uses CRLF line endings and this Write would turn it into LF (a whole-file diff). "
    "Write the content with \\r\\n line endings, or use the Edit tool."
)


def is_env_file(name: str) -> bool:
    base = os.path.basename(name.strip("'\""))
    if base == ".env" or (base.endswith(".env") and len(base) > 4):
        return True
    return base.startswith(".env.") and base.split(".")[-1].lower() not in ENV_OK_SUFFIXES


def split_heredocs(cmd: str) -> tuple[str, str]:
    """(command text without heredoc bodies, the bodies). Bodies are file content, not commands."""
    lines, bodies, pending = [], [], []
    for line in cmd.replace("\\\n", " ").split("\n"):
        if pending:
            if line.strip() == pending[0]:
                pending.pop(0)
            else:
                bodies.append(line)
            continue
        lines.append(line)
        pending.extend(m.group(2) for m in HEREDOC.finditer(line))
    return "\n".join(lines), "\n".join(bodies)


def segments(text: str) -> list[list[str]]:
    """Simple commands as token lists, split at ; && || | & and newlines. Quotes are respected."""
    out: list[list[str]] = []
    for line in text.split("\n"):
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        try:
            tokens = list(lex)
        except ValueError:  # unbalanced quotes: fall back to a rough split
            tokens = re.split(r"\s+", line.strip())
        current: list[str] = []
        for tok in tokens:
            if tok in SEPARATORS:
                if current:
                    out.append(current)
                current = []
            else:
                current.append(tok)
        if current:
            out.append(current)
    return out


def program(seg: list[str]) -> tuple[str, list[str]]:
    """(lower-case program name, its arguments), skipping VAR=x assignments and wrappers like sudo."""
    i = 0
    while i < len(seg) and (re.match(r"^\w+=", seg[i]) or seg[i] in WRAPPERS):
        i += 1
    if i >= len(seg):
        return "", []
    return os.path.basename(seg[i]).lower(), seg[i + 1 :]


def git_sub(args: list[str]) -> tuple[str, list[str]]:
    """git's subcommand and its arguments, skipping -C <dir> / -c <k=v> and other global flags."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-C", "-c") else 1
    return (args[i], args[i + 1 :]) if i < len(args) else ("", [])


def sweeping_git(sub: str, args: list[str]) -> bool:
    if sub == "add":
        for a in args:
            if a in (".", "./", ":/", "*", "--all") or (a.startswith("-") and not a.startswith("--") and "A" in a):
                return True
    if sub == "commit":
        skip = False
        for a in args:
            if skip:
                skip = False
                continue
            if a == "--all":
                return True
            if a.startswith("-") and not a.startswith("--"):
                if "a" in a[1:]:
                    return True
                skip = a[-1] in "mFCc" and len(a) >= 2  # -m <msg>: the message isn't a flag
    return False


def check_command(cmd: str, cwd: str) -> str | None:
    text, bodies = split_heredocs(cmd)
    segs = segments(text)

    for seg in segs:
        prog, args = program(seg)
        if prog in READERS and any(is_env_file(a) for a in args if not a.startswith("-")):
            return MSG_ENV

    m = re.search(r"\bgit\s+(?:-C\s+\S+\s+)?commit\b", text)
    if m:
        before = text[: m.start()]
        if TEST_RUNNER.search(before) and (SINGLE_PIPE.search(before) or ";" in before or "\n" in before.strip()):
            return MSG_COMMIT_ON_RED

    for seg in segs:
        prog, args = program(seg)
        if prog == "git" and sweeping_git(*git_sub(args)):
            return MSG_SWEEP
        if prog == "sed" and any(a == "--in-place" or re.match(r"^-[a-zA-Z]*i", a) for a in args):
            return MSG_EDIT.format(what="`sed -i`")
        if prog == "perl" and any(re.match(r"^-[a-zA-Z]*i", a) for a in args):
            return MSG_EDIT.format(what="`perl -i`")
        for i, tok in enumerate(seg[:-1]):
            if tok in (">>", ">") and Path(seg[i + 1]).suffix.lower() in CODE_EXT:
                target = Path(cwd or ".") / seg[i + 1]
                if tok == ">>" or target.is_file():
                    return MSG_EDIT.format(what=f"Shell redirection into code (`{tok} {seg[i + 1]}`)")

    if any(PYTHON.match(program(seg)[0]) for seg in segs):
        code = cmd if not bodies else bodies + "\n" + text
        if re.search(r"\.replace\(|\bre\.sub\(", code) and re.search(r"write_text\(|\.write\(", code):
            return MSG_EDIT.format(what="Python string-replace-and-write")
    return None


def is_root(path: str | None, cwd: str) -> bool:
    if not path or path.strip() in (".", "./"):
        return True
    p = os.path.normpath(os.path.join(cwd or ".", path))
    roots = {os.path.normpath(r) for r in (cwd, os.environ.get("CLAUDE_PROJECT_DIR")) if r}
    return p in roots


def check_grep(inp: dict, cwd: str) -> str | None:
    path, glob = inp.get("path"), str(inp.get("glob") or "")
    if path and is_env_file(str(path)):
        return MSG_ENV
    if ".env" in glob and not glob.startswith("!"):
        return MSG_ENV
    if not is_root(path, cwd) or inp.get("type") or (glob and not glob.startswith("!")):
        return None
    if glob.startswith("!") and ".env" in glob:
        return None
    return MSG_GREP_ENV


def check_write(inp: dict, cwd: str) -> str | None:
    path, content = inp.get("file_path"), inp.get("content")
    if not isinstance(path, str) or not isinstance(content, str) or "\n" not in content or "\r\n" in content:
        return None
    target = Path(cwd or ".") / path
    try:
        if target.is_file() and b"\r\n" in target.read_bytes():
            return MSG_CRLF.format(path=path)
    except OSError:
        pass
    return None


def check(event) -> str | None:
    """The block reason for one event (a plain command or a tool call), or None to let it run."""
    try:
        if not isinstance(event, dict):
            return None
        if isinstance(event.get("command"), str) and "tool_name" not in event:  # {"command": ..., "cwd": ...}
            return check_command(event["command"], str(event.get("cwd") or os.getcwd()))
        name, inp, cwd = event.get("tool_name"), event.get("tool_input"), str(event.get("cwd") or "")
        if not isinstance(inp, dict):
            return None
        if name in ("Bash", "PowerShell") and isinstance(inp.get("command"), str):
            return check_command(inp["command"], cwd)
        if name == "Read" and isinstance(inp.get("file_path"), str) and is_env_file(inp["file_path"]):
            return MSG_ENV
        if name == "Grep":
            return check_grep(inp, cwd)
        if name == "Write":
            return check_write(inp, cwd)
    except Exception:  # a bug in the guard must never block work
        return None
    return None


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--command":
        event = {"command": sys.argv[2], "cwd": os.getcwd()}
    else:
        try:
            event = json.loads(sys.stdin.read())
        except Exception:
            sys.exit(0)
    reason = check(event)
    if reason:
        print(f"guard: {reason}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
