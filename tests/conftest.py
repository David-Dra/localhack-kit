import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Tests must not depend on the developer's shell."""
    for var in ("LOCALHACK_PROFILE", "LOCALHACK_APP"):
        monkeypatch.delenv(var, raising=False)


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

    def install(handler):
        seen: list[httpx.Request] = []

        def wrapped(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(llm, "http_client", httpx.Client(transport=httpx.MockTransport(wrapped)))
        return seen

    return install
