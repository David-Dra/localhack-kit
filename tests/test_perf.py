"""Performance page (kit/perf.py, /api/perf*): Lemonade's counters, runtimes and the model comparison."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import perf
from kit.config import load_config
from kit.server import create_app

STATS = {
    "tokens_per_second": 31.5,
    "time_to_first_token": 0.12,
    "prompt_tokens": 400,
    "cache_tokens": 300,
    "output_tokens": 90,
    "request_count_total": 12,
    "prompt_tokens_total": 2000,
    "cache_tokens_total": 1300,
    "output_tokens_total": 800,
    "routing_decisions_total": 5,
    "routing_switches_total": 2,
    "live": {"active_requests": 1, "estimated_tokens_per_second": 28.0},
}

SYSTEM_INFO = {
    "Processor": "AMD Ryzen AI 9 HX 370",
    "recipes": {
        "llamacpp": {
            "backends": {
                "vulkan": {"state": "installed", "description": "Vulkan GPU"},
                "rocm": {"state": "installable", "description": "ROCm", "message": "lemonade backends install"},
                "cpu": {"state": "installed", "description": "CPU"},
            }
        },
        "flm": {"backends": {"npu": {"state": "unsupported", "description": "FastFlowLM", "tier": "beta"}}},
        "broken": {"backends": {"x": "not a dict"}},
    },
}

MODELS = [("mac-chat", ["chat"]), ("mac-embed", ["embeddings"]), ("big-chat", ["chat", "reasoning"])]


class FakeLemonade:
    def __init__(self):
        self.chats: list[dict] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path.endswith("/models"):
            data = [{"id": i, "object": "model", "created": 0, "owned_by": "x", "labels": lb} for i, lb in MODELS]
            return httpx.Response(200, json={"object": "list", "data": data})
        body = json.loads(req.content)
        self.chats.append(body)
        if body.get("max_tokens") == 1:
            return httpx.Response(200, json=chat_completion("ok", tokens=2, model=body["model"]))
        return httpx.Response(200, json=chat_completion("  Your data stays home.  ", tokens=40, model=body["model"]))


@pytest.fixture
def fake(lemonade):
    f = FakeLemonade()
    lemonade(f, info={"stats": STATS, "system-info": SYSTEM_INFO})
    return f


def test_live_reads_the_counters_and_the_cache_share(cfg, fake):
    out = perf.live(cfg)
    assert out["lemonade"] is True
    assert out["last"] == {
        "tokens_per_s": 31.5,
        "ttft_s": 0.12,
        "prompt_tokens": 400.0,
        "cache_tokens": 300.0,
        "output_tokens": 90.0,
    }
    assert out["totals"]["cache_share"] == 0.65
    assert out["totals"]["requests"] == 12 and out["totals"]["routing_switches"] == 2
    assert out["now"] == {"active_requests": 1.0, "tokens_per_s": 28.0}


def test_live_without_lemonade_or_with_odd_values(cfg, lemonade):
    lemonade(lambda r: httpx.Response(500))
    assert perf.live(cfg)["lemonade"] is False
    lemonade(lambda r: httpx.Response(500), info={"stats": {"tokens_per_second": "fast", "prompt_tokens_total": 0}})
    out = perf.live(cfg)
    assert out["lemonade"] is True and out["last"]["tokens_per_s"] is None
    assert out["totals"]["cache_share"] is None and out["now"]["active_requests"] is None


def test_runtimes_are_flattened_sorted_counted_and_amd_tagged(cfg, fake):
    rt = perf.runtimes(cfg)
    assert rt["processor"] == "AMD Ryzen AI 9 HX 370"
    assert [(r["recipe"], r["backend"], r["state"]) for r in rt["runtimes"]] == [
        ("llamacpp", "cpu", "installed"),
        ("llamacpp", "vulkan", "installed"),
        ("llamacpp", "rocm", "installable"),
        ("flm", "npu", "unsupported"),
    ]
    assert rt["counts"] == {"installed": 2, "installable": 1, "unsupported": 1}
    by = {r["backend"]: r for r in rt["runtimes"]}
    assert by["npu"]["amd"] == "Ryzen AI NPU" and by["npu"]["tier"] == "beta"
    assert by["rocm"]["amd"] and by["rocm"]["note"] == "lemonade backends install"
    assert by["vulkan"]["amd"] is None


def test_chat_models_are_the_downloaded_ones_labelled_chat(cfg, fake):
    assert perf.chat_models(cfg) == ["big-chat", "mac-chat"]


def test_bench_loads_first_then_measures_the_prompt(cfg, fake):
    r = perf.bench(cfg, "big-chat", "  why local?  ")
    warm, run = fake.chats
    assert warm["model"] == "big-chat" and warm["max_tokens"] == 1
    assert run["messages"] == [{"role": "user", "content": "why local?"}]
    assert run["max_tokens"] == perf.BENCH_MAX_TOKENS and run["temperature"] == 0
    assert r["model"] == "big-chat" and r["asked"] == "big-chat" and r["text"] == "Your data stays home."
    assert r["output_tokens"] == 39 and r["load_s"] >= 0 and r["ms"] >= 0
    assert set(r) >= {"ttft_s", "decode_tokens_per_s", "tokens_per_s", "device", "backend", "route"}


@pytest.mark.parametrize(
    ("model", "prompt", "message"),
    [
        ("mac-chat", "   ", "type a prompt"),
        ("mac-chat", "x" * (perf.BENCH_MAX_PROMPT + 1), "under 2000"),
        ("mac-embed", "hi", "lemonade pull mac-embed"),
        ("not-downloaded", "hi", "not a downloaded chat model"),
    ],
)
def test_bench_refuses_before_calling_a_model(cfg, fake, model, prompt, message):
    with pytest.raises(ValueError, match=message):
        perf.bench(cfg, model, prompt)
    assert fake.chats == []


def test_api(root, fake):
    make_app(root, "notes")
    client = TestClient(create_app(load_config(root=root)))
    page = client.get("/api/perf").json()
    assert page["models"] == ["big-chat", "mac-chat"]
    assert page["live"]["totals"]["requests"] == 12
    assert page["runtimes"]["counts"]["installed"] == 2
    assert page["hardware"]["processor"] == "AMD Ryzen AI 9 HX 370"
    assert client.get("/api/perf/live").json()["last"]["tokens_per_s"] == 31.5
    ok = client.post("/api/perf/bench", json={"model": "mac-chat", "prompt": "hi"})
    assert ok.status_code == 200 and ok.json()["model"] == "mac-chat"
    bad = client.post("/api/perf/bench", json={"model": "nope", "prompt": "hi"})
    assert bad.status_code == 400 and "not a downloaded chat model" in bad.json()["error"]
