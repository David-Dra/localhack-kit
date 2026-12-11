import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from conftest import chat_completion
from kit.capabilities import handpicked
from kit.config import load_config


def test_runs_raw_then_harness_with_retry(lemonade, tmp_path):
    seen = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "test-chat",
                            "labels": ["chat"],
                            "size": 1.2,
                            "recipe": "llamacpp",
                            "downloaded": True,
                        }
                    ]
                },
            )
        body = json.loads(request.content)
        seen.append(body)
        text = '{"action":"learn","group":"Allowed"}'
        if body.get("response_format") and len(body["messages"]) == 22:
            text = '{"action":"learn","group":"Invented"}'
        return httpx.Response(200, json=chat_completion(text, model="test-chat"))

    lemonade(handler)
    data = tmp_path / "decisions.jsonl"
    rows = [
        {
            "messages": [
                {"role": "user", "content": f"Title: My decision {index}\nAllowed groups: Allowed | Other"},
                {"role": "assistant", "content": '{"action":"learn","group":"Allowed"}'},
            ]
        }
        for index in range(3)
    ]
    data.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    streamed = []

    async def progress(result):
        streamed.append(result)

    result = asyncio.run(handpicked.run(["test-chat"], data, on_row=progress))
    assert result["rows"] == 3
    assert result["dataset"]["kind"] == "custom"
    assert result["models"] == streamed
    assert result["cloud"] is None
    assert result["verdict"]["model"] == "test-chat"
    assert streamed[0]["raw"]["both"] == streamed[0]["harness"]["both"] == 1
    assert "exact_matches" not in streamed[0]["harness"]
    assert streamed[0]["harness"]["schema"] == "enforced"
    assert streamed[0]["harness"]["retries"] == 3
    assert len(seen) == 9
    assert all(call["chat_template_kwargs"] == {"enable_thinking": False} for call in seen)
    assert "response_format" not in seen[0]
    assert seen[3]["response_format"]["json_schema"]["schema"]["properties"]["group"]["enum"] == ["Allowed", "Other"]
    assert "group is outside Allowed groups" in seen[4]["messages"][-1]["content"]


def test_verdict_chooses_smallest_qualifying_model():
    def row(name, score, size):
        return {"model": name, "harness": {"both": score}, "ram_gb": size}

    models = [row("small", 0.55, 1), row("large", 0.60, 3)]
    cloud = {"both": 0.583}
    assert handpicked.verdict(models, cloud) == {
        "kind": "local",
        "model": "small",
        "gap": None,
        "ram_saved_gb": 2,
    }
    assert handpicked.verdict(models, {"both": 0.66})["kind"] == "cloud"
    assert handpicked.verdict([row("unknown", 0.55, None), models[1]], cloud)["kind"] == "unknown"


def test_rejects_nonlocal_endpoint():
    cfg = replace(load_config(), lemonade_url="https://example.com/v1")
    with pytest.raises(ValueError, match="Lemonade on this machine"):
        asyncio.run(handpicked.run(["test-chat"], cfg=cfg))


def test_catalog_excludes_cloud_router_and_missing_checkpoints(lemonade):
    base = {"labels": ["chat"], "recipe": "llamacpp", "downloaded": True, "size": 1.2}
    catalog = [
        {**base, "id": "direct"},
        {**base, "id": "catalog-only", "downloaded": False},
        {**base, "id": "cloud", "recipe": "cloud"},
        {**base, "id": "untrusted", "recipe": "unknown"},
        {**base, "id": "router", "recipe": "collection.router"},
        {**base, "id": "cloud-provider", "cloud_provider": "some-provider"},
        {**base, "id": "missing", "checkpoint_status": [{"required": True, "present": False}]},
    ]
    lemonade(lambda _: httpx.Response(200, json={"data": catalog}))
    assert handpicked.available_models(load_config()) == [{"id": "direct", "size_gb": 1.2}]


def test_public_rows_are_distinct_and_held_out():
    samples = load_config().root / "apps" / "hand-picked" / "samples"
    public = samples / "public_demo.jsonl"
    examples = samples / "fewshot.jsonl"
    decisions = handpicked._read_decisions(public.name, public.read_bytes())
    examples = handpicked._read_decisions(examples.name, examples.read_bytes())
    assert len(decisions) == 10
    assert len({decision.expected["action"] for decision in decisions}) == 5
    assert {decision.item for decision in decisions}.isdisjoint(example.item for example in examples)


def test_rejects_answer_with_wrong_model_identity(lemonade):
    seen = []

    def handler(request):
        if request.method == "GET":
            model = {"id": "test-chat", "labels": ["chat"], "recipe": "llamacpp", "downloaded": True}
            return httpx.Response(200, json={"data": [model]})
        seen.append(request)
        return httpx.Response(
            200, json=chat_completion('{"action":"learn","group":"Outdoor skills"}', model="wrong-chat")
        )

    lemonade(handler)
    with pytest.raises(ValueError, match="did not confirm test-chat"):
        asyncio.run(handpicked.run(["test-chat"], dataset="public"))
    assert len(seen) == 1


def test_ram_text_is_read_as_gb():
    assert handpicked.ram_gb("31.6 GB") == 31.6
    assert handpicked.ram_gb("16384 MB") == 16.0
    assert handpicked.ram_gb(None) is None and handpicked.ram_gb("unknown") is None


def test_candidates_fit_ram_and_spread_from_small_to_large():
    models = [{"id": f"m{size}", "size_gb": size} for size in (0.5, 1, 2, 4, 9, 20)]
    models.append({"id": "nosize", "size_gb": None})
    # 16 GB RAM: 70% is 11.2 GB, so m20 is too big and nosize is never tested.
    assert handpicked.candidates(models, 16) == ["m0.5", "m2", "m9"]
    assert handpicked.candidates(models[:2], 16) == ["m0.5", "m1"]
    assert handpicked.candidates(models, 1) == ["m0.5"]
    assert handpicked.candidates(models, None, limit=2) == ["m0.5", "m20"]
    assert handpicked.candidates([], 16) == []
