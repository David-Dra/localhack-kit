import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Tests never reach the network: a socket may only connect to this machine (Lemonade is faked anyway)."""
    import socket

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def allowed(address) -> bool:
        return not isinstance(address, tuple) or str(address[0]) in LOCAL_HOSTS  # non-tuple = unix socket path

    def connect(self, address):
        if not allowed(address):
            raise OSError(f"tests must not use the network (tried {address!r})")
        return real_connect(self, address)

    def connect_ex(self, address):
        if not allowed(address):
            raise OSError(f"tests must not use the network (tried {address!r})")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    yield
    # main() (tests/test_main.py) turns the offline guard on for the whole process; left on, it sits under the next
    # test's wrapper and that test's guard checks never run. Runs before monkeypatch restores the real sockets.
    from kit import offline

    offline.uninstall()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Tests must not depend on the developer's shell."""
    for var in (
        "LOCALHACK_PROFILE",
        "LOCALHACK_APP",
        "LOCALHACK_LEMONADE_URL",
        "LOCALHACK_HOST",
        "LOCALHACK_LAN",
        "LOCALHACK_LAN_HOSTS",
        "LOCALHACK_PUBLIC_PORT",
        "LOCALHACK_TOKEN",
        "LOCALHACK_OFFLINE",
        "LOCALHACK_THINKING",
        "LOCALHACK_WEB",
        "LOCALHACK_SEARXNG_URL",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _no_local_models(monkeypatch, tmp_path_factory):
    """Tests behave the same whether or not setup fetched the OCR, face, injection and diarization models: they count
    as missing unless a test points kit.ocr.DIR / faces.MODEL / injection.MODEL_DIR / diarize.DIR at real or fake
    ones."""
    from kit import diarize, faces, injection, ocr

    missing = tmp_path_factory.getbasetemp() / "no-local-models"
    monkeypatch.setattr(diarize, "DIR", missing)
    monkeypatch.setattr(ocr, "DIR", missing)
    monkeypatch.setattr(faces, "MODEL", missing / "face.onnx")
    monkeypatch.setattr(injection, "MODEL_DIR", missing)


@pytest.fixture(autouse=True)
def _no_homebase_heartbeat(monkeypatch):
    """The server's background Homebase check never runs in tests; a test that needs it sets BACKGROUND back on."""
    from kit import homebase

    monkeypatch.setattr(homebase, "BACKGROUND", False)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A throwaway repo root with config.yaml and two profiles."""
    (tmp_path / "config.yaml").write_text("profile: mac\napp: study-buddy\n")
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "mac.yaml").write_text(
        "lemonade_url: http://localhost:13305/api/v1\n"
        "models:\n"
        "  chat: mac-chat\n"
        "  vision: mac-vision\n"
        "  embed: mac-embed\n"
        "  stt: mac-stt\n"
        "  tts: mac-tts\n"
        "  image: mac-image\n"
    )
    (profiles / "cpu.yaml").write_text(
        "lemonade_url: http://127.0.0.1:9999/api/v1\nmodels:\n  chat: cpu-chat\n  embed: cpu-embed\n"
    )
    return tmp_path


def make_app(
    root: Path, name: str, entry: str = "chat", ui: str = "text", prompts: dict | None = None, **extra
) -> Path:
    """Create apps/<name>/ with app.yaml and prompt files under a test root."""
    import yaml

    app_dir = root / "apps" / name
    (app_dir / "prompts").mkdir(parents=True)
    spec = {"title": name.title(), "description": f"{name} test app", "entry": entry, "ui": ui, **extra}
    (app_dir / "app.yaml").write_text(yaml.safe_dump(spec))
    for pname, text in (prompts or {"system": "You help. Question: {{input}}"}).items():
        (app_dir / "prompts" / f"{pname}.md").write_text(text)
    return app_dir


@pytest.fixture
def cfg(root):
    from kit.config import load_config

    return load_config(root=root)


def chat_completion(text: str = "hi", tokens: int = 5, model: str = "mac-chat") -> dict:
    """A minimal OpenAI chat.completion body, as Lemonade returns it."""
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": tokens - 1, "total_tokens": tokens},
    }


@pytest.fixture
def lemonade(monkeypatch):
    """Fake Lemonade: `lemonade(handler)` routes every client call to handler(request) -> httpx.Response.

    Returns the list of requests seen, so tests can inspect bodies.
    """
    import httpx

    from kit import llm

    def install(handler, info: dict | None = None):
        """info: bodies for Lemonade's GET health / stats / system-info (absent = 404). Those requests describe the
        hardware after a call; they go to `info`, not to `handler`, and are not counted in the returned list."""
        seen: list[httpx.Request] = []

        def wrapped(request: httpx.Request) -> httpx.Response:
            leaf = request.url.path.rsplit("/", 1)[-1]
            if request.method == "GET" and leaf in ("health", "stats", "system-info"):
                body = (info or {}).get(leaf)
                return httpx.Response(200, json=body) if body is not None else httpx.Response(404)
            seen.append(request)
            return handler(request)

        llm._placement.clear()
        monkeypatch.setattr(llm, "http_client", httpx.Client(transport=httpx.MockTransport(wrapped)))
        return seen

    return install
