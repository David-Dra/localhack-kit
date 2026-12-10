"""The agent guard (tools/guard.py): one blocked and one safe case per rule, and each way a harness can call it."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "tools" / "guard.py"


def _load():
    spec = importlib.util.spec_from_file_location("guard", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = _load()


def bash(cmd, cwd="/repo"):
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd}


def tool(name, cwd="/repo", **tool_input):
    return {"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": tool_input, "cwd": cwd}


def blocked(event):
    return guard.check(event) is not None


# --- tests piped or ;-chained into a commit
@pytest.mark.parametrize(
    "cmd",
    [
        "pytest -q | tail -1 && git commit -m x",
        ".venv/bin/python -m pytest -q 2>&1 | tail -3 && git commit -qm 'feat: x'",
        "pytest -q; git commit -m x",
        "bash tests/test_board.sh | tail -1 && git commit -m x",
    ],
)
def test_test_pipe_before_commit_blocked(cmd):
    reason = guard.check(bash(cmd))
    assert reason and "own command" in reason


@pytest.mark.parametrize(
    "cmd",
    ["pytest -q", "pytest -q | tail -1", "pytest -q && git commit -m x", "git commit -m 'fix: pipe | in message'"],
)
def test_tests_alone_or_chained_with_and_pass(cmd):
    assert not blocked(bash(cmd))


# --- sweeping git add / commit -a
@pytest.mark.parametrize(
    "cmd",
    ["git add -A", "git add .", "git add --all", "git commit -am 'x'", "git commit -a -m x", "cd kit && git add -A"],
)
def test_sweeping_add_blocked(cmd):
    reason = guard.check(bash(cmd))
    assert reason and "by name" in reason


@pytest.mark.parametrize(
    "cmd",
    [
        "git add kit/llm.py",
        "git add ./kit/llm.py tests/",
        "git commit -m 'add all the -a things'",
        "git commit --amend",
    ],
)
def test_add_by_name_passes(cmd):
    assert not blocked(bash(cmd))


# --- in-place edits of code from the shell
def test_sed_in_place_blocked():
    assert "Edit tool" in guard.check(bash("sed -i 's/a/b/' kit/x.py"))
    assert blocked(bash("sed -i '' 's/a/b/' web/style.css"))
    assert blocked(bash("perl -pi -e 's/a/b/' kit/x.py"))


def test_sed_read_only_passes():
    assert not blocked(bash("sed -n '1,20p' kit/x.py"))


def test_python_replace_and_write_blocked():
    cmd = (
        """python -c "from pathlib import Path; p=Path('kit/x.py'); """
        """p.write_text(p.read_text().replace('a','b'))" kit/x.py"""
    )
    assert "Edit tool" in guard.check(bash(cmd))
    heredoc = (
        "python3 - <<'EOF'\nimport re\nt=open('kit/x.py').read()\nopen('kit/x.py','w').write(re.sub('a','b',t))\nEOF"
    )
    assert blocked(bash(heredoc))


def test_python_replace_without_write_passes():
    assert not blocked(bash("""python -c "print('a-b'.replace('-', '_'))" """))


def test_heredoc_append_to_code_blocked():
    assert "Edit tool" in guard.check(bash("cat >> kit/x.py <<EOF\nx = 1\nEOF"))
    assert blocked(bash("printf 'x' >> web/style.css"))


def test_heredoc_new_file_or_log_passes(tmp_path):
    assert not blocked(bash("cat > notes/new.py <<EOF\nx = 1\nEOF", cwd=str(tmp_path)))
    assert not blocked(bash("echo done >> runs/out.log"))


def test_heredoc_overwrite_of_existing_code_blocked(tmp_path):
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "x.py").write_text("x = 1\n")
    assert blocked(bash("cat > kit/x.py <<'EOF'\nx = 2\nEOF", cwd=str(tmp_path)))


# --- env files
@pytest.mark.parametrize("cmd", ["cat .env", "grep TOKEN .env.local", "head -3 apps/x/.env", "Get-Content .env"])
def test_printing_env_blocked(cmd):
    reason = guard.check(bash(cmd))
    assert reason and ".env" in reason


@pytest.mark.parametrize("cmd", ["cat .env.example", "cp .env.example .env", "ls -a"])
def test_env_example_and_copy_pass(cmd):
    assert not blocked(bash(cmd))


def test_read_env_blocked():
    assert blocked(tool("Read", file_path="/repo/.env"))
    assert blocked(tool("Read", file_path="/repo/deploy/prod.env"))
    assert not blocked(tool("Read", file_path="/repo/.env.example"))
    assert not blocked(tool("Read", file_path="/repo/kit/llm.py"))


def test_powershell_env_blocked():
    assert blocked(tool("PowerShell", command="Get-Content .env"))


def test_grep_repo_root_needs_env_exclusion():
    assert "!**/*.env" in guard.check(tool("Grep", pattern="TOKEN"))
    assert blocked(tool("Grep", pattern="TOKEN", path="/repo"))
    assert not blocked(tool("Grep", pattern="TOKEN", glob="!**/*.env"))
    assert not blocked(tool("Grep", pattern="TOKEN", path="/repo/kit"))
    assert not blocked(tool("Grep", pattern="TOKEN", glob="*.py"))


# --- line endings
def test_write_lf_over_crlf_blocked(tmp_path):
    f = tmp_path / "setup.ps1"
    f.write_bytes(b"Write-Host 1\r\nWrite-Host 2\r\n")
    reason = guard.check(tool("Write", file_path=str(f), content="Write-Host 1\nWrite-Host 2\n"))
    assert reason and "CRLF" in reason
    assert not blocked(tool("Write", file_path=str(f), content="Write-Host 1\r\nWrite-Host 3\r\n"))
    assert not blocked(tool("Write", file_path=str(tmp_path / "new.ps1"), content="x\n"))


# --- robustness and the real entry point
@pytest.mark.parametrize("event", [{}, {"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": None}, "nope", []])
def test_unparseable_event_passes(event):
    assert guard.check(event) is None


def run_hook(stdin, *args):
    return subprocess.run([sys.executable, str(HOOK), *args], input=stdin, capture_output=True, text=True, timeout=30)


def test_main_exit_codes():
    r = run_hook(json.dumps(bash("git add -A")))
    assert r.returncode == 2
    assert "by name" in r.stderr
    assert run_hook(json.dumps(bash("git status"))).returncode == 0
    assert run_hook("not json").returncode == 0


def test_any_harness_can_call_it():
    # a plain command, as an argument or as {"command": ...} on stdin: no harness-specific event shape needed
    assert run_hook("", "--command", "git add -A").returncode == 2
    assert run_hook("", "--command", "git status").returncode == 0
    assert run_hook(json.dumps({"command": "git commit -a -m x", "cwd": "/repo"})).returncode == 2
    assert run_hook(json.dumps({"command": "ls", "cwd": "/repo"})).returncode == 0


def test_harness_adapters_only_call_repo_scripts():
    # Rules and scripts live in the repo; a harness's own config may only point at them.
    claude = json.loads((ROOT / ".claude" / "settings.json").read_text())
    hook = claude["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert "tools/py.sh" in hook and "tools/guard.py" in hook
    assert not list((ROOT / ".claude").glob("hooks/*"))  # no scripts inside a harness folder
    t3 = json.loads((ROOT / "t3.json").read_text())
    setup = next(s for s in t3["scripts"] if s["name"] == "setup")
    assert setup["command"] == "bash scripts/worktree-setup.sh"
