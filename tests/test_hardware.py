import httpx
from fastapi.testclient import TestClient

from conftest import chat_completion
from kit import llm, smoke
from kit.server import create_app

HEALTH = {
    "all_models_loaded": [
        {"model_name": "mac-chat", "device": "npu", "recipe": "ryzenai-llm", "type": "llm"},
        {"model_name": "mac-embed", "device": "gpu", "recipe": "llamacpp", "type": "embedding"},
    ]
}
STATS = {"time_to_first_token": 0.4213, "tokens_per_second": 31.27}
RYZEN = {
    "Processor": "AMD Ryzen AI 9 HX 370",
    "Physical Memory": "32 GB",
    "devices": {
        "amd_npu": {"available": True, "name": "AMD Ryzen AI NPU", "utilization": 0.42},
        "amd_gpu": [{"available": True, "name": "AMD Radeon 890M", "vram_gb": 16.0}],
        "cpu": {"available": True, "name": "AMD Ryzen AI 9 HX 370"},
        "nvidia_gpu": [{"available": False, "name": "", "error": "not detected"}],
    },
}
MAC = {
    "Processor": "Apple M4",
    "devices": {
        "amd_gpu": [],
        "amd_npu": {"available": False, "name": "Apple M4", "error": "NPU not supported on macOS"},
        "metal": {"available": True, "name": "Apple M4", "vram_gb": 11.84},
        "cpu": {"available": True, "name": "Apple M4", "error": " | Failed to get maximum frequency"},
    },
}


def ok(_req):
    return httpx.Response(200, json=chat_completion("hi"))


def test_answer_says_where_it_ran_and_how_fast(cfg, lemonade):
    lemonade(ok, info={"health": HEALTH, "stats": STATS})
    r = llm.chat(cfg, [{"role": "user", "content": "hi"}])
    assert (r.device, r.backend, r.ttft_s, r.decode_tokens_per_s) == ("NPU", "ryzenai-llm", 0.421, 31.3)


def test_agent_answers_say_where_they_ran(cfg, lemonade):
    """The agent loop (and GAIA) call Lemonade directly, not through llm.chat: they still get the device."""
    from kit.capabilities import agent

    def tool_free() -> str:
        """Unused."""
        return ""

    lemonade(ok, info={"health": HEALTH})
    r = agent.run_openai(cfg, "sys", [tool_free], "hi")
    assert (r.device, r.backend) == ("NPU", "ryzenai-llm")


def test_voice_answers_say_where_they_ran(cfg, lemonade):
    from conftest import make_app
    from kit.apps import load_app
    from kit.capabilities import voice

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "buy milk"})
        if req.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"RIFF")
        return ok(req)

    lemonade(handler, info={"health": HEALTH, "stats": STATS})
    make_app(cfg.root, "notes", entry="voice", ui="audio")
    r = voice.pipeline(cfg, load_app(cfg.root, "notes"), b"RIFFwav", "n.wav")
    assert (r["device"], r["backend"], r["ttft_s"], r["decode_tokens_per_s"]) == ("NPU", "ryzenai-llm", 0.421, 31.3)


def test_custom_user_models_are_found_without_their_prefix(cfg, lemonade):
    health = {"all_models_loaded": [{"model_name": "MedGemma-2-E4B-it-GGUF", "device": "gpu", "recipe": "llamacpp"}]}
    lemonade(ok, info={"health": health})
    r = llm.chat(cfg, [{"role": "user", "content": "hi"}], model="user.MedGemma-2-E4B-it-GGUF")
    assert (r.device, r.backend) == ("GPU", "llamacpp")


def test_thinking_is_off_unless_allowed(cfg, lemonade, monkeypatch):
    import json

    seen = lemonade(ok)
    llm.chat(cfg, [{"role": "user", "content": "hi"}], extra_body={"top_k": 64})
    body = json.loads(seen[-1].content)
    assert body["chat_template_kwargs"] == {"enable_thinking": False} and body["top_k"] == 64
    monkeypatch.setenv("LOCALHACK_THINKING", "1")
    llm.chat(cfg, [{"role": "user", "content": "hi"}])
    assert "chat_template_kwargs" not in json.loads(seen[-1].content)


def test_no_hardware_info_never_breaks_an_answer(cfg, lemonade):
    lemonade(ok)  # Lemonade answers 404 for health / stats
    r = llm.chat(cfg, [{"role": "user", "content": "hi"}])
    assert r.text == "hi" and r.device is None and r.ttft_s is None


def test_placement_is_cached_between_answers(cfg, lemonade, monkeypatch):
    lemonade(ok, info={"health": HEALTH, "stats": STATS})
    calls = []
    real = llm.loaded_models
    monkeypatch.setattr(llm, "loaded_models", lambda c: calls.append(1) or real(c))
    for _ in range(3):
        llm.chat(cfg, [{"role": "user", "content": "hi"}])
    assert len(calls) == 1


def test_hardware_on_a_ryzen_ai_laptop(cfg, lemonade):
    lemonade(ok, info={"system-info": RYZEN, "health": HEALTH})
    hw = llm.hardware(cfg)
    assert [(d["label"], d["name"]) for d in hw["devices"]] == [
        ("NPU", "AMD Ryzen AI NPU"),
        ("GPU", "AMD Radeon 890M"),
        ("CPU", "AMD Ryzen AI 9 HX 370"),
    ]
    assert hw["devices"][0]["utilization"] == 0.42 and hw["devices"][1]["vram_gb"] == 16.0
    assert hw["loaded"][0] == {"model": "mac-chat", "device": "NPU", "backend": "ryzenai-llm", "type": "llm"}
    assert (
        smoke.hardware_line(hw)
        == "AMD Ryzen AI 9 HX 370 · NPU (AMD Ryzen AI NPU) · GPU (AMD Radeon 890M) · CPU (AMD Ryzen AI 9 HX 370)"
    )


def test_hardware_on_a_mac_says_why_there_is_no_npu(cfg, lemonade):
    lemonade(ok, info={"system-info": MAC})
    hw = llm.hardware(cfg)
    npu = next(d for d in hw["devices"] if d["kind"] == "amd_npu")
    assert not npu["available"] and npu["note"] == "NPU not supported on macOS"
    assert "GPU (Apple M4)" in smoke.hardware_line(hw)


def test_hardware_endpoint(cfg, lemonade):
    lemonade(ok, info={"system-info": RYZEN, "health": HEALTH})
    body = TestClient(create_app(cfg)).get("/api/hardware").json()
    assert body["lemonade"] and body["processor"] == "AMD Ryzen AI 9 HX 370" and len(body["loaded"]) == 2


def test_hardware_endpoint_without_lemonade(cfg, lemonade):
    lemonade(ok)
    body = TestClient(create_app(cfg)).get("/api/hardware").json()
    assert body == {"lemonade": False, "processor": None, "memory": None, "os": None, "devices": [], "loaded": []}
