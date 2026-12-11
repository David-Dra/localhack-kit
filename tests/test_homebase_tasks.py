"""apps/homebase/skills/tasks.py: to-do list, inbox tasks, briefing, review (sandbox in tmp_path)."""

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest

from kit.capabilities.agent import tool_schema

PATH = Path(__file__).resolve().parents[1] / "apps" / "homebase" / "skills" / "tasks.py"


@pytest.fixture
def tasks(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("homebase_tasks_under_test", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SANDBOX", tmp_path)
    (tmp_path / "mail").mkdir()
    return mod


def _mail(root, name, subject, body, read=False, sent="Thu, 10 Dec 2026 09:00:00 +0100"):
    status = "Status: RO\n" if read else ""
    (root / "mail" / name).write_text(
        f"From: Anna <anna@example.com>\nTo: me@example.com\nSubject: {subject}\nDate: {sent}\n{status}\n{body}\n"
    )


def test_module_shape(tasks):
    assert tasks.GROUP == "tasks"
    assert [f.__name__ for f in tasks.TOOLS] == [
        "add_task",
        "list_tasks",
        "complete_task",
        "tasks_from_inbox",
        "daily_briefing",
        "weekly_review",
    ]
    for fn in tasks.TOOLS:
        assert tool_schema(fn)["function"]["description"]
    props = tool_schema(tasks.add_task)["function"]["parameters"]["properties"]
    assert set(props) == {"text", "due", "source"} and props["due"].get("description")


def test_add_list_complete(tasks, tmp_path):
    assert tasks.add_task("Buy milk", "2099-01-01", "me") == "added: Buy milk (due 2099-01-01)"
    assert "already" in tasks.add_task("buy milk")
    tasks.add_task("Call the bank")
    text = (tmp_path / "todo.md").read_text()
    assert "- [ ] Buy milk (due: 2099-01-01) (from: me)" in text
    assert "Buy milk" in tasks.list_tasks("open") and "Call the bank" in tasks.list_tasks("bank")
    assert tasks.complete_task("milk") == "done: Buy milk"
    assert "Buy milk" not in tasks.list_tasks()
    assert "Buy milk" in tasks.list_tasks("done")
    assert "no open task" in tasks.complete_task("milk")
    assert tasks.list_tasks("overdue") == "no overdue tasks"


def test_complete_ambiguous(tasks):
    tasks.add_task("Pay rent")
    tasks.add_task("Pay phone bill")
    assert "several" in tasks.complete_task("pay")
    assert tasks.complete_task("pay rent") == "done: Pay rent"


def test_tasks_from_inbox_only_unread(tasks, tmp_path):
    _mail(tmp_path, "a.eml", "Lease", "Hi!\nPlease send the signed lease by Friday. Thanks.")
    _mail(tmp_path, "b.eml", "Old", "Please water the plants.", read=True)
    _mail(tmp_path, "c.eml", "Hello", "Just saying hi, nothing to do.")
    out = tasks.tasks_from_inbox()
    assert "1 task(s)" in out and "signed lease" in out
    listed = tasks.list_tasks("all")
    assert "(due 2026-12-11)" in listed  # Friday after Thu 10 Dec 2026
    assert "plants" not in listed
    assert "mail:a.eml" in (tmp_path / "todo.md").read_text()
    assert "no new" in tasks.tasks_from_inbox()  # idempotent


def test_daily_briefing(tasks, tmp_path):
    (tmp_path / "calendar.ics").write_text(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20261211T090000\nSUMMARY:Dentist\nEND:VEVENT\n"
        "BEGIN:VEVENT\nDTSTART;VALUE=DATE:20261212\nSUMMARY:Party\nEND:VEVENT\nEND:VCALENDAR\n"
    )
    tasks.add_task("Pay electricity bill", "2026-12-14")
    tasks.add_task("Send report", "2026-12-11")
    _mail(tmp_path, "inv.eml", "Invoice 42", "See attached.")
    out = tasks.daily_briefing("2026-12-11")
    assert out.startswith("Good morning. For Friday, December 11 you have 1 event, 1 task due, 2 bills")
    assert "1 new email" in out and "Dentist at 09:00" in out
    assert "- task: Send report" in out and "- bill: Invoice 42" in out and "Party" not in out
    assert tasks.daily_briefing("tomorrow").startswith("error")


def test_weekly_review(tasks):
    today = date.today()
    tasks.add_task("Old thing", (today - timedelta(days=2)).isoformat())
    tasks.add_task("Soon thing", (today + timedelta(days=3)).isoformat())
    tasks.add_task("Finished")
    tasks.complete_task("Finished")
    out = tasks.weekly_review()
    assert out.startswith("Weekly review: 1 done, 2 open, 1 overdue.")
    assert "overdue: Old thing" in out and "due soon: Soon thing" in out and "done: Finished" in out
