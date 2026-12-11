import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "notes.py"
_spec = importlib.util.spec_from_file_location("homebase_notes", _PATH)
notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(notes)


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(notes, "SANDBOX", tmp_path)
    return tmp_path


def test_module_shape():
    assert notes.GROUP == "notes"
    for fn in notes.TOOLS:
        assert fn.__doc__


def test_write_list_find_append(sandbox):
    assert "notes/groceries.md" in notes.write_note("Groceries", "milk and eggs", "home, Shopping")
    notes.write_note("Plan", "ship the demo", "work")
    assert "Groceries [home, shopping]" in notes.list_notes()
    assert "Groceries" in notes.find_notes(query="EGGS")
    assert "Plan" not in notes.find_notes(query="eggs")
    assert "Plan" in notes.find_notes(tag="work")
    notes.append_to_note("Groceries", "bread")
    assert "bread" in (sandbox / "notes" / "groceries.md").read_text()
    with pytest.raises(ValueError):
        notes.append_to_note("missing", "x")


def test_title_cannot_escape(sandbox):
    notes.write_note("../../etc/passwd", "x")
    assert (sandbox / "notes" / "etc-passwd.md").exists()
    with pytest.raises(ValueError):
        notes.write_note("../..", "x")


def test_transcript_actions(sandbox):
    out = notes.note_from_transcript("Call with Sam about the launch. Todo: send slides.\nremind me to book a room")
    assert "2 action(s)" in out
    text = (sandbox / "notes" / "call-with-sam-about-the-launch.md").read_text()
    assert "- [ ] send slides" in text
    assert "- [ ] remind me to book a room" in text


def test_export(sandbox):
    notes.write_note("A", "alpha", "work")
    notes.write_note("B", "beta", "home")
    assert "1 note(s)" in notes.export_notes("work")
    text = (sandbox / "out" / "notes-work.md").read_text()
    assert "alpha" in text and "beta" not in text
    assert "2 note(s)" in notes.export_notes()
