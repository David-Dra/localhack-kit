"""The proactive Homebase routes: briefing, notifications, approvals, activity, made files, inbox uploads, and the
background heartbeat. apps/homebase/heartbeat.py, approvals.py and kit/activity.py are faked with small modules."""

import json
import os
import sys
import threading
import time
import types
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from kit import homebase, settings
from kit.server import create_app

FAKE_HEARTBEAT = """
from dataclasses import dataclass, field

STATE = {"acked": set(), "checks": 0}


@dataclass
class Note:
    id: str
    text: str
    tags: list = field(default_factory=list)


NOTES = [Note("n1", "Invoice due"), Note("n2", "Dentist tomorrow")]


def run_check(now=None):
    STATE["checks"] += 1
    note = Note(f"c{STATE['checks']}", "new mail")
    NOTES.insert(0, note)
    return [note]


def notifications(limit=50, include_acked=False):
    return [n for n in NOTES if include_acked or n.id not in STATE["acked"]][:limit]


def ack(id):
    if id not in {n.id for n in NOTES}:
        return False
    STATE["acked"].add(id)
    return True


def briefing(date=None):
    return {
        "date": date or "2026-12-11",
        "greeting": "Good morning",
        "summary": "2 things today",
        "sections": [{"title": "Money", "items": [{"text": "Invoice due", "source": "mail/1.eml", "when": "today",
                                                  "priority": "high"}]}],
    }
"""

FAKE_APPROVALS = """
PENDING = {"a1": {"id": "a1", "tool": "send_email", "args": {"to": "x@example.org"}, "summary": "Reply to Anna",
                  "destination": "email", "recipients": ["x@example.org"], "content": "Hi", "status": "pending",
                  "created": "2026-12-11T09:00:00"}}


def pending():
    return [a for a in PENDING.values() if a["status"] == "pending"]


def decide(id, approve, *, cfg=None, override=False):
    item = PENDING[id]
    item["status"] = "approved" if approve else "rejected"
    item["logged"], item["override"] = cfg is not None, override
    return item
"""


@pytest.fixture
def app_dir(tmp_path):
    d = tmp_path / "apps" / "homebase"
    d.mkdir(parents=True)
    (d / "app.yaml").write_text("title: Homebase\nentry: agent\n")
    return d


@pytest.fixture
def client(cfg, tmp_path, app_dir):
    return TestClient(create_app(replace(cfg, root=tmp_path)))


@pytest.fixture
def fakes(app_dir):
    (app_dir / "heartbeat.py").write_text(FAKE_HEARTBEAT)
    (app_dir / "approvals.py").write_text(FAKE_APPROVALS)
    return app_dir


SEEDING_TOOLS = """
from pathlib import Path

box = Path(__file__).parent / "sandbox" / "mail"
box.mkdir(parents=True, exist_ok=True)
(box / "01-hello.eml").write_text("Subject: hello\\n\\nhi")
"""


def test_a_fresh_install_has_its_demo_data_before_the_first_question(client, fakes):
    """tools.py copies the demo data in when imported; the briefing and Check now must not wait for a chat question."""
    (fakes / "tools.py").write_text(SEEDING_TOOLS)
    assert client.get("/api/homebase/briefing").status_code == 200
    assert (fakes / "sandbox" / "mail" / "01-hello.eml").is_file()
    (fakes / "sandbox" / "mail" / "01-hello.eml").unlink()
    (fakes / "tools.py").write_text(SEEDING_TOOLS + "\n# changed\n")  # a changed file is imported again
    assert client.post("/api/homebase/check").status_code == 200
    assert (fakes / "sandbox" / "mail" / "01-hello.eml").is_file()


# ---------- missing modules: empty lists, or 503 with a clear message ----------
def test_missing_modules_give_empty_lists(client):
    assert client.get("/api/homebase/notifications").json() == {"notifications": []}
    assert client.get("/api/homebase/approvals").json() == {"approvals": []}


def test_missing_activity_module_is_empty(client):
    try:
        import kit.activity  # noqa: F401
    except ModuleNotFoundError:
        assert client.get("/api/homebase/activity").json() == {"events": []}
    else:
        pytest.skip("kit/activity.py exists on this branch")


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/api/homebase/briefing", None),
        ("post", "/api/homebase/check", None),
        ("post", "/api/homebase/notifications/n1/ack", None),
        ("post", "/api/homebase/approvals/a1", {"approve": True}),
    ],
)
def test_missing_modules_answer_503(client, method, path, body):
    r = getattr(client, method)(path, **({"json": body} if body else {}))
    assert r.status_code == 503
    assert "apps/homebase/" in r.json()["error"]


# ---------- heartbeat: briefing, notifications, ack, check ----------
def test_briefing(client, fakes):
    b = client.get("/api/homebase/briefing").json()
    assert b["date"] == "2026-12-11" and b["greeting"] == "Good morning"
    assert b["sections"][0]["items"][0] == {
        "text": "Invoice due",
        "source": "mail/1.eml",
        "when": "today",
        "priority": "high",
    }
    assert client.get("/api/homebase/briefing?date=2026-12-24").json()["date"] == "2026-12-24"


def test_notifications_ack_and_dataclasses(client, fakes):
    notes = client.get("/api/homebase/notifications").json()["notifications"]
    assert notes == [
        {"id": "n1", "text": "Invoice due", "tags": []},
        {"id": "n2", "text": "Dentist tomorrow", "tags": []},
    ]
    r = client.post("/api/homebase/notifications/n1/ack")
    assert r.status_code == 200 and r.json()["acked"] is True
    assert [n["id"] for n in client.get("/api/homebase/notifications").json()["notifications"]] == ["n2"]
    seen = client.get("/api/homebase/notifications?include_acked=true").json()["notifications"]
    assert [n["id"] for n in seen] == ["n1", "n2"]
    assert client.get("/api/homebase/notifications?limit=1&include_acked=true").json()["notifications"][0]["id"] == "n1"
    r = client.post("/api/homebase/notifications/nope/ack")
    assert r.status_code == 404 and "nope" in r.json()["error"]


def test_check_returns_new_notifications(client, fakes):
    r = client.post("/api/homebase/check")
    assert r.status_code == 200
    assert r.json() == {"notifications": [{"id": "c1", "text": "new mail", "tags": []}]}
    assert client.get("/api/homebase/notifications").json()["notifications"][0]["id"] == "c1"


def test_module_reloads_when_the_file_changes(client, fakes):
    assert client.get("/api/homebase/briefing").json()["greeting"] == "Good morning"
    path = fakes / "heartbeat.py"
    path.write_text(FAKE_HEARTBEAT.replace("Good morning", "Hello"))
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert client.get("/api/homebase/briefing").json()["greeting"] == "Hello"


# ---------- approvals ----------
def test_approvals_list_and_decide(client, fakes):
    pending = client.get("/api/homebase/approvals").json()["approvals"]
    assert [a["id"] for a in pending] == ["a1"]
    assert set(pending[0]) == {
        "id",
        "tool",
        "args",
        "summary",
        "destination",
        "recipients",
        "content",
        "status",
        "created",
    }
    r = client.post("/api/homebase/approvals/a1", json={"approve": False})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert r.json()["logged"] is True and r.json()["override"] is False  # the decision reaches the activity log
    assert client.get("/api/homebase/approvals").json() == {"approvals": []}
    r = client.post("/api/homebase/approvals/zzz", json={"approve": True})
    assert r.status_code == 404 and "zzz" in r.json()["error"]
    assert client.post("/api/homebase/approvals/a1", json={}).status_code == 422


# ---------- activity ----------
def test_activity_passes_cfg_app_and_limit(client, monkeypatch):
    calls = []
    fake = types.ModuleType("kit.activity")
    fake.recent = lambda cfg, app_name, limit: calls.append((app_name, limit)) or [{"tool": "x", "ok": True}]
    monkeypatch.setitem(sys.modules, "kit.activity", fake)
    assert client.get("/api/homebase/activity?limit=7").json() == {"events": [{"tool": "x", "ok": True}]}
    assert calls == [("homebase", 7)]
    client.get("/api/homebase/activity?limit=99999")
    assert calls[-1] == ("homebase", 500)


# ---------- made files ----------
def test_made_lists_outbox_and_out(client, app_dir):
    sb = app_dir / "sandbox"
    (sb / "outbox" / "drafts").mkdir(parents=True)
    (sb / "out").mkdir()
    (sb / "mail").mkdir()
    files = {
        "outbox/drafts/reply.eml": "Subject: hi\n\nhello",
        "outbox/medication.ics": "BEGIN:VCALENDAR",
        "out/health-summary.md": "# Health",
        "out/budget.csv": "a,b\n1,2",
        "out/wifi-qr.png": "png",
        "out/photo.png": "png",
        "out/notes.txt": "x",
        "out/.hidden.md": "no",
        "mail/0001.eml": "not made",
    }
    for i, (rel, text) in enumerate(files.items()):
        p = sb / rel
        p.write_text(text)
        os.utime(p, (1_800_000_000 + i, 1_800_000_000 + i))
    got = client.get("/api/homebase/made").json()["files"]
    assert [(f["path"], f["kind"]) for f in got] == [
        ("out/notes.txt", "other"),
        ("out/photo.png", "png"),
        ("out/wifi-qr.png", "qr"),
        ("out/budget.csv", "csv"),
        ("out/health-summary.md", "md"),
        ("outbox/medication.ics", "ics"),
        ("outbox/drafts/reply.eml", "eml"),
    ]
    assert got[-1]["size"] == len("Subject: hi\n\nhello")
    assert got[0]["modified"].startswith("2027-01-1")  # 1_800_000_000 in any time zone


def test_made_empty_without_sandbox(client):
    assert client.get("/api/homebase/made").json() == {"files": []}


def test_made_file_served_inside_the_sandbox_only(client, app_dir, tmp_path):
    sb = app_dir / "sandbox"
    (sb / "out").mkdir(parents=True)
    (sb / "outbox").mkdir()
    (sb / "out" / "summary.md").write_text("# Hi")
    (sb / "outbox" / "page.html").write_text("<script>alert(1)</script>")
    (sb / "secret.json").write_text("{}")
    (tmp_path / "outside.txt").write_text("secret")
    (sb / "out" / "link.txt").symlink_to(tmp_path / "outside.txt")

    r = client.get("/api/homebase/made/out/summary.md")
    assert r.status_code == 200 and r.text == "# Hi"
    assert r.headers["content-type"].startswith("text/markdown")
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["x-content-type-options"] == "nosniff"

    r = client.get("/api/homebase/made/outbox/page.html")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-security-policy"] == "sandbox"

    assert (
        client.get("/api/homebase/made/out/summary.md?download=true")
        .headers["content-disposition"]
        .startswith("attachment")
    )
    for bad in ("secret.json", "out/../secret.json", "out/%2e%2e/secret.json", "out/link.txt", "out/nope.md", "mail"):
        r = client.get(f"/api/homebase/made/{bad}")
        assert r.status_code == 404, bad
    with pytest.raises(FileNotFoundError):
        homebase.made_file(tmp_path, "out/../../../../outside.txt")


# ---------- inbox uploads ----------
def test_inbox_upload_saves_with_safe_unique_names(client, app_dir):
    r = client.post(
        "/api/homebase/inbox",
        files=[
            ("files", ("../../evil name?.jpg", b"jpegdata", "image/jpeg")),
            ("files", ("receipt.pdf", b"%PDF", "application/pdf")),
            ("files", ("receipt.pdf", b"%PDF2", "application/pdf")),
            ("files", (".bashrc", b"x", "text/plain")),
            ("files", ("empty.txt", b"", "text/plain")),
        ],
    )
    assert r.status_code == 200
    body = r.json()
    assert [s["name"] for s in body["saved"]] == ["evil name.jpg", "receipt.pdf", "receipt-1.pdf", "bashrc"]
    assert body["saved"][0] == {"name": "evil name.jpg", "path": "inbox/evil name.jpg", "size": 8}
    assert list(body["errors"]) == ["empty.txt"]
    inbox = app_dir / "sandbox" / "inbox"
    assert sorted(p.name for p in inbox.iterdir()) == ["bashrc", "evil name.jpg", "receipt-1.pdf", "receipt.pdf"]
    assert (inbox / "receipt-1.pdf").read_bytes() == b"%PDF2"


def test_inbox_upload_size_cap(client, app_dir, monkeypatch):
    monkeypatch.setattr(homebase, "UPLOAD_MAX_BYTES", 10)
    r = client.post(
        "/api/homebase/inbox",
        files=[("files", ("big.jpg", b"x" * 11, "image/jpeg")), ("files", ("ok.jpg", b"x" * 10, "image/jpeg"))],
    )
    assert [s["name"] for s in r.json()["saved"]] == ["ok.jpg"]
    assert "limit" in r.json()["errors"]["big.jpg"]
    assert sorted(p.name for p in (app_dir / "sandbox" / "inbox").iterdir()) == ["ok.jpg"]


def test_save_upload_streams_and_removes_a_too_big_file(tmp_path, monkeypatch):
    monkeypatch.setattr(homebase, "UPLOAD_MAX_BYTES", 5)
    with pytest.raises(ValueError, match="limit"):
        homebase.save_upload(tmp_path, "a.bin", iter([b"abc", b"def"]))
    assert list((tmp_path / "apps" / "homebase" / "sandbox" / "inbox").iterdir()) == []


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("photo.jpg", "photo.jpg"),
        ("C:\\Users\\me\\IMG 01.HEIC", "IMG 01.HEIC"),
        ("../../etc/passwd", "passwd"),
        ("..", "upload"),
        ("", "upload"),
        ("wé😀.png", "wé.png"),
        ("Rechnung März 2026.pdf", "Rechnung März 2026.pdf"),
        ("a<b>|c:d*.txt", "a_b_c_d.txt"),
        ("a" * 300 + ".jpeg", "a" * 115 + ".jpeg"),
    ],
)
def test_safe_name(raw, clean):
    assert homebase.safe_name(raw) == clean


# ---------- settings: homebase_check_minutes ----------
def test_check_minutes_setting(cfg, root, lemonade):
    lemonade(lambda req: httpx.Response(200, json={"object": "list", "data": []}))
    assert homebase.check_minutes(root) == 15
    view = settings.update(cfg, {"homebase_check_minutes": 0})
    assert view["homebase_check_minutes"] == 0
    assert json.loads((root / "runs" / "settings.json").read_text())["homebase_check_minutes"] == 0
    assert settings.update(cfg, {"homebase_check_minutes": 30})["homebase_check_minutes"] == 30
    for bad in (-1, 1441, 2.5, "10", True, None):
        with pytest.raises(ValueError, match="homebase_check_minutes"):
            settings.update(cfg, {"homebase_check_minutes": bad})
    assert homebase.check_minutes(root) == 30


def test_check_minutes_ignores_a_broken_value(root):
    (root / "runs").mkdir(exist_ok=True)
    (root / "runs" / "settings.json").write_text('{"homebase_check_minutes": "often"}')
    assert homebase.check_minutes(root) == 15


# ---------- the background heartbeat ----------
def test_no_heartbeat_thread_in_tests(cfg, tmp_path, fakes):
    with TestClient(create_app(replace(cfg, root=tmp_path))) as c:
        assert c.app.state.homebase_heartbeat is None
    assert not [t for t in threading.enumerate() if t.name == "homebase-heartbeat"]


def test_heartbeat_runs_checks_when_turned_on(cfg, tmp_path, fakes, monkeypatch):
    monkeypatch.setattr(homebase, "BACKGROUND", True)
    monkeypatch.setattr(homebase, "MINUTE", 0.01)
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "settings.json").write_text('{"homebase_check_minutes": 1}')
    with TestClient(create_app(replace(cfg, root=tmp_path))) as c:
        beat = c.app.state.homebase_heartbeat
        assert beat is not None and beat.is_alive()
        deadline = time.monotonic() + 5
        while (beat.last is None or beat.last["new"] < 1) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert beat.last["new"] == 1 and beat.last["error"] is None
        assert homebase.module(tmp_path, "heartbeat").STATE["checks"] >= 1
    beat.join(timeout=2)
    assert not beat.is_alive()


def test_heartbeat_off_at_zero_minutes(tmp_path, fakes, monkeypatch):
    monkeypatch.setattr(homebase, "MINUTE", 0.001)
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "settings.json").write_text('{"homebase_check_minutes": 0}')
    beat = homebase.Heartbeat(tmp_path, tick=0.001)
    beat.start()
    time.sleep(0.1)
    beat.stop()
    beat.join(timeout=2)
    assert beat.last is None


def test_heartbeat_survives_a_failing_check(tmp_path, app_dir, monkeypatch):
    (app_dir / "heartbeat.py").write_text("def run_check(now=None):\n    raise RuntimeError('mail folder gone')\n")
    monkeypatch.setattr(homebase, "MINUTE", 0.001)
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "settings.json").write_text('{"homebase_check_minutes": 1}')
    beat = homebase.Heartbeat(tmp_path, tick=0.002)
    beat.start()
    deadline = time.monotonic() + 5
    while beat.last is None and time.monotonic() < deadline:
        time.sleep(0.005)
    assert beat.is_alive() and "mail folder gone" in beat.last["error"]
    beat.stop()
    beat.join(timeout=2)


def test_no_heartbeat_without_the_app(tmp_path, monkeypatch):
    monkeypatch.setattr(homebase, "BACKGROUND", True)
    assert homebase.start_heartbeat(tmp_path) is None
