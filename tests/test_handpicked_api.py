import asyncio
import json

import httpx

from kit.capabilities import handpicked
from kit.server import create_app


def test_run_progress_conflict_replay_and_recovery(cfg, monkeypatch):
    async def exercise():
        started = asyncio.Event()
        finish = asyncio.Event()
        row = {"model": "small", "raw": {"both": 0.4}, "harness": {"both": 0.8}}
        result = {"rows": 10, "models": [row], "dataset": {"kind": "public"}, "verdict": {"kind": "local"}}

        async def run(models, *, cfg, on_row, dataset):
            assert models == ["small", "large"] and dataset == "public"
            await on_row(row)
            started.set()
            await finish.wait()
            return result

        monkeypatch.setattr(handpicked, "run", run)
        transport = httpx.ASGITransport(app=create_app(cfg))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            path = "/api/handpicked/run"
            body = {"models": ["small", "large"], "dataset": "public"}
            assert (await client.post(path, headers={"origin": "http://example.test"}, json=body)).status_code == 403
            assert (await client.get("/api/handpicked/replay")).status_code == 404
            task = asyncio.create_task(client.post(path, json=body))
            await asyncio.wait_for(started.wait(), timeout=5)
            assert (await client.get("/api/handpicked/status")).json() == {"running": True, "models": [row]}
            assert (await client.post(path, json=body)).status_code == 409
            finish.set()
            assert (await task).json() == result
            assert (await client.get("/api/handpicked/replay")).json() == result

            async def fail(*args, **kwargs):
                raise ValueError("Missing selected model")

            monkeypatch.setattr(handpicked, "run", fail)
            assert (await client.post(path, json=body)).status_code == 400
            assert not (await client.get("/api/handpicked/status")).json()["running"]
            assert (await client.get("/api/handpicked/replay")).json() == result

    asyncio.run(exercise())


def test_replay_bundled_result_without_models(cfg):
    sample = cfg.root / "apps/hand-picked/samples/public_run.json"
    sample.parent.mkdir(parents=True)
    sample.write_text(json.dumps({"dataset": {"kind": "public"}, "rows": 10}))
    last_run = cfg.root / "runs/handpicked/last_run.json"

    async def exercise():
        transport = httpx.ASGITransport(app=create_app(cfg))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            data = (await client.get("/api/handpicked/replay")).json()
            assert data["bundled"] and data["dataset"]["kind"] == "public"
            last_run.parent.mkdir(parents=True)
            last_run.write_text(json.dumps({"dataset": {"kind": "private"}, "rows": 48}))
            assert (await client.get("/api/handpicked/replay")).json()["rows"] == 48
            assert (await client.get("/api/handpicked/replay?bundled=true")).json() == data

    asyncio.run(exercise())


def test_run_without_models_lets_hand_picked_choose(cfg, monkeypatch):
    seen = {}

    async def run(models, *, cfg, on_row, dataset):
        seen.update(models=models, dataset=dataset)
        return {"rows": 0, "models": [], "verdict": {"kind": "unknown"}}

    monkeypatch.setattr(handpicked, "run", run)
    monkeypatch.setattr(handpicked, "auto_candidates", lambda cfg: ["tiny", "mid"])

    async def exercise():
        transport = httpx.ASGITransport(app=create_app(cfg))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            assert (await client.post("/api/handpicked/run", json={})).status_code == 200

    asyncio.run(exercise())
    assert seen == {"models": ["tiny", "mid"], "dataset": None}
