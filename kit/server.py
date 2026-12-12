"""FastAPI app: JSON API under /api, the static page from web/ at /."""

from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Body, FastAPI, Form, Request, UploadFile, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from kit import (
    bench,
    capabilities,
    cutout,
    edit,
    faces,
    homebase,
    llm,
    offline,
    perf,
    playground,
    pool,
    realtime,
    router,
    sandbox,
    sessions,
    settings,
    toolbox,
    wake,
    web,
)
from kit.access import LOOPBACK, Access, TokenGate, qr_svg, socket_refusal
from kit.apps import AppSpec, NotFound, RunRequest, list_apps, load_app
from kit.capabilities import agent, data, docs, vault, voice
from kit.config import ROOT, Config
from kit.playground import Variant

WEB_DIR = ROOT / "web"
SPEAK_MAX_CHARS = 2000  # one /speak call; the page sends a sentence or two at a time so speech starts sooner
MODEL_START_ERRORS = {"model_not_found", "model_not_supported", "model_load_error", "model_load_refused"}


def run_worker_csp(origin: str) -> str:
    pyodide = f"{origin}/vendor/pyodide/"
    return f"default-src 'none'; script-src {pyodide} 'wasm-unsafe-eval'; connect-src {pyodide}"


@dataclass
class PlaygroundRequest:
    app: str
    input: str = ""
    image: str | None = None
    session: str = "default"
    a: Variant = field(default_factory=Variant)
    b: Variant = field(default_factory=Variant)


@dataclass
class MisoRetry:
    model: str
    device: str


@dataclass
class MisoRequest:
    input: str
    retry: MisoRetry | None = None


@dataclass
class HandPickedRequest:
    models: tuple[str, ...] = ()  # empty: Hand Picked chooses the models itself
    dataset: Literal["public", "private"] | None = None  # None: the private set when it exists


@asynccontextmanager
async def _lifespan(api: FastAPI):
    """While the server runs: every vault app's inbox folder is watched (files dropped there get filed), and Homebase's
    heartbeat checks for news every `homebase_check_minutes` (settings page; 0 = off)."""
    cfg: Config = api.state.cfg
    try:
        found = list_apps(cfg.root)
    except ValueError:
        found = []  # a broken app.yaml is reported by /api/apps; it must not stop the server
    watchers = [
        vault.InboxWatcher(lambda a=a: capabilities.app_config(cfg, a), a)  # fresh each round: settings may change
        for a in found
        if a.entry == "vault" and vault.inbox_dir(a) is not None
    ]
    for w in watchers:
        w.start()
    beat = homebase.start_heartbeat(cfg.root)
    api.state.homebase_heartbeat = beat
    yield
    for w in watchers:
        w.stop()
    if beat:
        beat.stop()


def create_app(cfg: Config, access: Access | None = None) -> FastAPI:
    api = FastAPI(title="Hand Picked", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=_lifespan)
    api.state.cfg = cfg
    if access:  # LAN mode: everyone but this machine needs the access token
        api.add_middleware(TokenGate, access=access)

    @api.middleware("http")
    async def _static_headers(request: Request, call_next):
        """▶ Run (web/run.js) runs Python in web/run-worker.js. A worker obeys the CSP its own script is sent with:
        this one may load web/vendor/pyodide and nothing else, so the code cannot call the kit's API or the internet.
        The page's files get Cache-Control: no-cache, so after an update the browser checks the ETag (a cheap 304)
        instead of running yesterday's JavaScript from its heuristic cache."""
        with homebase.request_config(cfg):
            resp = await call_next(request)
        path = request.url.path
        if path == "/run-worker.js":
            resp.headers["Content-Security-Policy"] = run_worker_csp(f"{request.url.scheme}://{request.url.netloc}")
        if not path.startswith("/api/") and "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    @api.get("/api/access")
    def access_info():
        """LAN mode links and QR codes for a phone. Anyone who can call this already holds the token."""
        if not access:
            return {"lan": False}
        urls = access.urls()
        return {"lan": True, "https": access.https, "urls": urls, "qr": [qr_svg(u) for u in urls]}

    @api.exception_handler(llm.LemonadeError)
    async def _lemonade(_: Request, e: llm.LemonadeError):
        return JSONResponse({"error": str(e)}, status_code=e.status)

    @api.exception_handler(NotFound)
    async def _not_found(_: Request, e: NotFound):
        return JSONResponse({"error": str(e)}, status_code=404)

    @api.exception_handler(FileNotFoundError)
    async def _no_file(_: Request, e: FileNotFoundError):
        return JSONResponse({"error": str(e)}, status_code=404)

    @api.exception_handler(ValueError)
    async def _bad_value(_: Request, e: ValueError):
        return JSONResponse({"error": str(e)}, status_code=400)

    @api.exception_handler(KeyError)
    async def _bad_prompt(_: Request, e: KeyError):  # a prompt placeholder with no value
        return JSONResponse({"error": str(e.args[0]) if e.args else str(e)}, status_code=400)

    @api.get("/api/health")
    def health():
        out = {
            "lemonade": False,
            "url": cfg.lemonade_url,
            "profile": cfg.profile,
            "models": cfg.models,
            "models_missing": [],
            "offline": offline.status(),
            "web": web.enabled(),  # python -m kit --online: read_url / web_search / web-agent may reach the internet
        }
        try:
            have = set(llm.downloaded_models(cfg))
        except llm.LemonadeError as e:
            out["error"] = str(e)
            return out
        out["lemonade"] = True
        out["models_missing"] = sorted({m for m in cfg.models.values() if m and m not in have})
        return out

    @api.get("/api/hardware")
    def hardware():
        """The machine as Lemonade sees it: processor, NPU / GPU / CPU (and why one is missing), loaded models."""
        return llm.hardware(cfg)

    last_score = cfg.root / "runs" / "handpicked" / "last_run.json"
    score_state = {"running": False, "models": []}

    def local_request(request: Request):
        if not request.client or request.client.host not in LOOPBACK or request.url.hostname not in LOOPBACK:
            raise HTTPException(403, "Run Hand Picked on this computer using localhost.")
        if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
            raise HTTPException(403, "Open Hand Picked on this computer.")

    @api.get("/api/handpicked/status")
    async def handpicked_status(request: Request):
        local_request(request)
        return score_state

    @api.get("/api/handpicked/options")
    def handpicked_options(request: Request):
        from kit.capabilities import handpicked

        local_request(request)
        models = handpicked.available_models(cfg)
        ram = handpicked.ram_gb(llm.hardware(cfg).get("memory"))
        return {
            "models": models,
            "candidates": handpicked.candidates(models, ram),
            "ram_gb": ram,
            "ram_limit_gb": round(handpicked.RAM_SHARE * ram, 1) if ram else None,
            "private": (cfg.root / "apps/hand-picked/samples/test.jsonl").is_file(),
        }

    @api.get("/api/handpicked/replay")
    async def handpicked_replay(request: Request, bundled: bool = False):
        local_request(request)
        recorded = cfg.root / "apps/hand-picked/samples/public_run.json"
        try:
            if not bundled:
                try:
                    return json.loads(last_score.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    pass
            return {**json.loads(recorded.read_text(encoding="utf-8")), "bundled": True}
        except FileNotFoundError:
            raise HTTPException(404, "There is no saved comparison on this computer yet.") from None
        except (OSError, ValueError, TypeError):
            raise HTTPException(409, "The saved run could not be read. Run the comparison again.") from None

    @api.post("/api/handpicked/run")
    async def handpicked_run(request: Request, selection: HandPickedRequest | None = None):
        from kit.capabilities import handpicked

        local_request(request)
        if score_state["running"]:
            raise HTTPException(409, "A comparison is already running.")
        score_state.update(running=True, models=[])

        async def progress(row):
            score_state["models"].append(row)

        try:
            if selection and selection.models:
                models = list(selection.models)
            else:
                models = await asyncio.to_thread(handpicked.auto_candidates, cfg)
            dataset = selection.dataset if selection else None
            result = await handpicked.run(models, cfg=cfg, on_row=progress, dataset=dataset)
            last_score.parent.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", dir=last_score.parent, encoding="utf-8", delete=False) as f:
                    temporary = Path(f.name)
                    json.dump(result, f, allow_nan=False)
                temporary.replace(last_score)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            return result
        finally:
            score_state["running"] = False

    @api.get("/api/apps")
    def apps():
        found = list_apps(cfg.root)
        if cfg.app.startswith("_") and cfg.app not in {a.name for a in found}:
            try:  # `--app _template` shows a hidden app so it can be tried before it is copied
                found.append(load_app(cfg.root, cfg.app))
            except NotFound:
                pass
        return {"default": cfg.app, "profile": cfg.profile, "apps": [a.public() for a in found]}

    @api.get("/api/apps/{name}")
    def app_info(name: str):
        return load_app(cfg.root, name).public()

    def run_app(app: AppSpec, req: RunRequest):
        if not req.model:
            req = replace(req, model=sessions.model_for(cfg, app, req.session))
        result = capabilities.run(cfg, app, req).public()
        message = {"input": req.input, "prompt": req.prompt, "had_image": bool(req.image), **result}
        sessions.append(cfg, app, req.session, message)
        return result

    @api.post("/api/apps/{name}/run")
    def run(name: str, req: RunRequest):
        return run_app(load_app(cfg.root, name), req)

    @api.post("/api/miso/run")
    def miso_run(req: MisoRequest):
        app = load_app(cfg.root, "homebase")
        default = sessions.model_for(cfg, app, "default") or capabilities.app_config(cfg, app).models.get("chat", "")
        if req.retry and (req.retry.model, req.retry.device) not in llm.resident_tool_models(cfg):
            return JSONResponse({"error": "The retry model is no longer ready on that device."}, status_code=409)
        try:
            result = run_app(app, RunRequest(input=req.input, model=req.retry.model if req.retry else default))
        except agent.ToolRoutingError as error:
            if req.retry or error.code not in MODEL_START_ERRORS:
                raise
            body = {"error": "The selected model couldn’t start for this request."}
            failed = default.removeprefix("user.")
            for model, device in llm.resident_tool_models(cfg):
                if model.removeprefix("user.") != failed:
                    body["retry"] = asdict(MisoRetry(model, device))
                    break
            return JSONResponse(body, status_code=error.status)
        # Ignore the short-lived placement cache. The device comes from Lemonade after this answer.
        result["device"], result["backend"] = llm.placement(cfg, result["model"], fresh=True)
        return result

    # ---------- saved sessions ----------
    @api.get("/api/apps/{name}/sessions")
    def sessions_list(name: str):
        return {"sessions": sessions.summaries(cfg, load_app(cfg.root, name))}

    @api.post("/api/apps/{name}/sessions")
    def sessions_create(name: str, body: Annotated[dict | None, Body()] = None):
        return sessions.create(cfg, load_app(cfg.root, name), model=(body or {}).get("model"))

    @api.get("/api/apps/{name}/sessions/{sid}")
    def sessions_get(name: str, sid: str):
        return sessions.get(cfg, load_app(cfg.root, name), sid)

    @api.patch("/api/apps/{name}/sessions/{sid}")
    def sessions_update(name: str, sid: str, body: Annotated[dict, Body()]):
        return sessions.update(cfg, load_app(cfg.root, name), sid, body)

    @api.delete("/api/apps/{name}/sessions/{sid}")
    def sessions_delete(name: str, sid: str):
        app = load_app(cfg.root, name)
        sessions.delete(cfg, app, sid)
        docs.clear(cfg, app, sid)  # documents and tables uploaded in that session go with it
        data.clear(app, sid)
        return {"deleted": sid}

    @api.get("/api/apps/{name}/models")
    def app_models(name: str):
        """Downloaded models that fit this app (by Lemonade label), and the profile's default for it."""
        app = load_app(cfg.root, name)
        role = sessions.ROLE.get(app.entry, "chat")
        default = capabilities.app_config(cfg, app).models.get(role)
        out = {"role": role, "default": default, "models": []}
        try:
            info = llm.downloaded_model_info(cfg)
        except llm.LemonadeError as e:
            out["error"] = str(e)
            return out
        label = sessions.LABEL.get(app.entry, "chat")
        out["models"] = sorted(m["id"] for m in info if m["labels"] is None or label in m["labels"])
        return out

    # ---------- toolbox (kit/toolbox.py): tools any app can call when the page's 🛠 switch is on ----------
    @api.get("/api/apps/{name}/toolbox", tags=["toolbox"])
    def toolbox_info(name: str):
        app = load_app(cfg.root, name)
        ctx = toolbox.Context(cfg, app, RunRequest())
        return {**toolbox.info(cfg, app), "notes": [n["note"] for n in toolbox.read_notes(ctx)]}

    @api.delete("/api/apps/{name}/memory", tags=["toolbox"])
    def toolbox_forget(name: str):
        """Delete the notes the remember tool saved for this app."""
        return {"deleted": toolbox.forget(toolbox.Context(cfg, load_app(cfg.root, name), RunRequest()))}

    @api.post("/api/apps/{name}/docs")
    async def docs_add(name: str, files: list[UploadFile], session: str = Form("default")):
        app = load_app(cfg.root, name)
        added, errors = {}, {}
        for f in files:
            data = await f.read()
            try:
                added[f.filename] = await run_in_threadpool(
                    docs.add_document, capabilities.app_config(cfg, app), app, session, f.filename, data
                )
            except (ValueError, llm.LemonadeError) as e:
                errors[f.filename] = str(e)
        return {"added": added, "errors": errors}

    # ---------- data (Data Desk): CSV tables per session, questions answered with read-only SQL ----------
    @api.post("/api/apps/{name}/tables", tags=["data"])
    async def tables_add(name: str, files: list[UploadFile], session: str = Form("default")):
        app = load_app(cfg.root, name)
        added, errors = {}, {}
        for f in files:
            raw = await f.read()
            try:
                added[f.filename] = await run_in_threadpool(data.add_table, app, session, f.filename, raw)
            except ValueError as e:
                errors[f.filename] = str(e)
        return {"added": added, "errors": errors}

    @api.post("/api/apps/{name}/tables/sample", tags=["data"])
    def tables_sample(name: str, sample: Annotated[str, Body()], session: Annotated[str, Body()] = "default"):
        """Load one of apps/<name>/samples/*.csv into the session."""
        return data.add_sample(load_app(cfg.root, name), session, sample)

    @api.get("/api/apps/{name}/tables", tags=["data"])
    def tables_list(name: str, session: str = "default"):
        app = load_app(cfg.root, name)
        _, engine = data.guard()
        return {"tables": data.tables(app, session), "samples": data.samples(app), "engine": engine}

    @api.delete("/api/apps/{name}/tables", tags=["data"])
    def tables_clear(name: str, session: str = "default"):
        return {"cleared": data.clear(load_app(cfg.root, name), session)}

    @api.post("/api/apps/{name}/audio")
    async def audio(
        name: str,
        file: UploadFile,
        prompt: str = Form("system"),
        model: str | None = Form(None),
        session: str = Form("default"),
    ):
        app = load_app(cfg.root, name)
        data = await file.read()
        result = await run_in_threadpool(
            voice.pipeline,
            capabilities.app_config(cfg, app),
            app,
            data,
            file.filename or "audio.wav",
            prompt,
            model or sessions.model_for(cfg, app, session),
        )
        sessions.append(cfg, app, session, {"input": "", "prompt": prompt, **result})
        return result

    @api.get("/api/apps/{name}/audio-samples", tags=["voice"])
    def audio_samples(name: str):
        """The app's sample recordings (apps/<name>/samples/*.wav), offered as ▶ Try the sample."""
        return {"samples": voice.samples(load_app(cfg.root, name))}

    @api.get("/api/apps/{name}/audio-samples/{sample}", tags=["voice"])
    def audio_sample(name: str, sample: str):
        return FileResponse(voice.sample_path(load_app(cfg.root, name), sample), media_type="audio/wav")

    @api.post("/api/apps/{name}/transcribe")
    async def transcribe(name: str, file: UploadFile):
        """Speech to text for any app (the page's 🎙 button). WAV: the page converts recordings first."""
        app = load_app(cfg.root, name)
        data = await file.read()
        t0 = time.perf_counter()
        text = await run_in_threadpool(
            voice.transcribe, capabilities.app_config(cfg, app), data, file.filename or "audio.wav"
        )
        return {"text": text, "ms": int((time.perf_counter() - t0) * 1000)}

    @api.post("/api/apps/{name}/speak", response_class=Response)
    async def speak(
        name: str, text: Annotated[str, Body(embed=True)], voice_name: Annotated[str | None, Body(alias="voice")] = None
    ):
        """Text to speech (WAV) in the app's voice, or `voice` (the settings page's ▶ Try). Citations, links and
        markdown are left out."""
        app = load_app(cfg.root, name)
        if voice_name is not None and not voice.VOICE_NAME.match(voice_name):
            raise ValueError(f"'{voice_name}' is not a kokoro voice name (like af_heart)")
        wav = await run_in_threadpool(
            voice.speak,
            capabilities.app_config(cfg, app),
            voice.speakable(text, SPEAK_MAX_CHARS),
            voice_name or voice.app_voice(app, cfg),
        )
        return Response(wav, media_type="audio/wav")

    @api.get("/api/apps/{name}/files/{path:path}")
    def sandbox_file(name: str, path: str):
        file = sandbox.resolve(load_app(cfg.root, name), path)
        # The model wrote this file: if it is HTML, its scripts must not run with this page's origin.
        return FileResponse(file, headers={"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"})

    @api.get("/api/apps/{name}/docs")
    def docs_list(name: str, session: str = "default"):
        app = load_app(cfg.root, name)
        counts = docs.files(cfg, app, session)
        return {
            "files": counts,
            "chunks": sum(counts.values()),
            "max_chunks": docs.MAX_CHUNKS,
            "types": list(docs.TYPES),
            "ranked_by": docs.reranker(capabilities.app_config(cfg, app)) or "similarity",
        }

    @api.delete("/api/apps/{name}/docs")
    def docs_clear(name: str, session: str = "default"):
        return {"cleared": docs.clear(cfg, load_app(cfg.root, name), session)}

    # ---------- vault: the open interface other tools use (LAN mode: send the token as a Bearer header) ----------
    def vault_app(name: str):
        app = load_app(cfg.root, name)
        if app.entry != "vault":
            raise NotFound(f"app '{name}' is not a vault (entry: {app.entry})")
        return app

    @api.get("/api/apps/{name}/vault", tags=["vault"])
    def vault_list(name: str):
        """Every filed document (newest first), the folders, deadlines coming up and the inbox folder's state."""
        app = vault_app(name)
        idx = vault.load(app)
        docs_ = sorted(idx.docs, key=lambda d: (d.date or "", d.id), reverse=True)
        return {
            "documents": [vault.public(app, d) for d in docs_],
            "folders": vault.folders(idx),
            "upcoming": vault.upcoming(app),
            "inbox": vault.inbox_status(app),
        }

    @api.get("/api/apps/{name}/vault/upcoming", tags=["vault"])
    def vault_upcoming(name: str, days: int = vault.UPCOMING_DAYS):
        """Deadlines (warranty end, payment due, notice period) from today to `days` ahead, and recently passed."""
        found = vault.upcoming(vault_app(name), max(1, min(days, 3650)))
        return {"today": vault.today().isoformat(), "upcoming": found}

    @api.post("/api/apps/{name}/vault", tags=["vault"])
    async def vault_add(name: str, files: list[UploadFile], previews: Annotated[list[str] | None, Form()] = None):
        """File documents (.pdf .xml .md .txt .jpg .png .webp). `previews`: optional smaller data URLs of photos, in the
        same order as `files` ("" for the others); the vision model reads those instead of the full photo."""
        app = vault_app(name)
        filed, errors = [], {}
        for i, f in enumerate(files):
            data = await f.read()
            preview = (previews or [])[i] if i < len(previews or []) else None
            try:
                filed.append(
                    await run_in_threadpool(
                        vault.ingest, capabilities.app_config(cfg, app), app, f.filename or "document", data, preview
                    )
                )
            except (ValueError, llm.LemonadeError) as e:
                errors[f.filename or f"file {i + 1}"] = str(e)
        return {"filed": filed, "errors": errors}

    @api.get("/api/apps/{name}/vault/search", tags=["vault"])
    def vault_search(name: str, q: str, k: int = vault.TOP_K):
        """The closest passages, without asking the chat model."""
        app = vault_app(name)
        hits = vault.search(capabilities.app_config(cfg, app), app, q, max(1, min(k, 50)))
        return {"passages": [vault._passage(app, h, set()) for h in hits]}

    @api.get("/api/apps/{name}/vault/{doc_id}", tags=["vault"])
    def vault_get(name: str, doc_id: int):
        """One document's details and the text the vault read from it."""
        app = vault_app(name)
        doc = vault.load(app).by_id().get(doc_id)
        if doc is None:
            raise NotFound(f"no document D{doc_id} in the vault")
        return {**vault.public(app, doc), "text": vault.text_of(app, doc_id)}

    @api.delete("/api/apps/{name}/vault/{doc_id}", tags=["vault"])
    def vault_delete(name: str, doc_id: int):
        """Remove a document: its file, its index entries and any folder left empty."""
        return {"deleted": vault.delete(vault_app(name), doc_id)}

    # ---------- settings page (web/settings.html): saved in runs/settings.json, applied without a restart ----------
    @api.get("/api/settings", tags=["settings"])
    def settings_get():
        return settings.view(cfg)

    @api.put("/api/settings", tags=["settings"])
    def settings_put(changes: Annotated[dict, Body()]):
        """Change any of: profile, app, models {role: name or "" for the profile's}, thinking, voice."""
        return settings.update(cfg, changes)

    # ---------- live captions (kit/realtime.py): the microphone relayed to Lemonade's realtime transcription ----------
    @api.get("/api/realtime", tags=["voice"])
    def realtime_status():
        """Whether the 🎙 button can show words while you speak, and if not, why (it then records, then transcribes)."""
        return realtime.status(cfg)

    @api.websocket("/api/realtime")
    async def realtime_socket(ws: WebSocket):
        client = ws.client.host if ws.client else ""
        refusal = socket_refusal(access, client, ws.headers, ws.cookies)
        if refusal:
            await ws.close(code=1008, reason=refusal[:120])
            return
        await ws.accept()
        try:
            url, model = await run_in_threadpool(realtime.upstream, cfg)
        except (realtime.Unavailable, llm.LemonadeError) as e:
            await ws.send_json({"type": "error", "message": str(e)})
            await ws.close()
            return
        await realtime.relay(ws, url, model)
        with contextlib.suppress(RuntimeError):  # the browser may already be gone
            await ws.close()

    # ---------- ✂ cut-out (kit/cutout.py): background removal on this machine ----------
    @api.get("/api/cutout", tags=["images"])
    def cutout_status():
        """Whether ✂ can remove backgrounds here (the IS-Net model is fetched by setup), and if not, why."""
        return {"available": True} if cutout.available() else {"available": False, "reason": cutout.MISSING}

    @api.post("/api/cutout", tags=["images"])
    def cutout_run(image: Annotated[str, Body(embed=True)]):
        """A photo or picture (data:image/... URL) -> the same with a transparent background (base64 PNG)."""
        if not cutout.available():
            raise ValueError(cutout.MISSING)
        b64, ms = cutout.cut_out_b64(image if image.startswith("data:") else f"data:image/png;base64,{image}")
        return {"image_b64": b64, "ms": ms}

    # ---------- 🙈 blur faces (kit/faces.py): YuNet face detection on this machine ----------
    @api.get("/api/faces", tags=["images"])
    def faces_status():
        """Whether 🙈 can blur faces here (the YuNet model is fetched by setup), and if not, why."""
        return {"available": True} if faces.available() else {"available": False, "reason": faces.MISSING}

    @api.post("/api/faces", tags=["images"])
    def faces_run(image: Annotated[str, Body(embed=True)]):
        """A photo or picture (data:image/... URL) -> the same with every face pixelated (base64 PNG, no metadata)."""
        if not faces.available():
            raise ValueError(faces.MISSING)
        b64, n, ms = faces.blur_faces_b64(image if image.startswith("data:") else f"data:image/png;base64,{image}")
        return {"image_b64": b64, "faces": n, "ms": ms}

    # ---------- ✏️ edit a picture (kit/edit.py): the profile's edit model, through Lemonade ----------
    @api.get("/api/edit", tags=["images"])
    def edit_status():
        """Whether ✏️ can edit pictures here (an edit model is set and downloaded), and if not, why."""
        ok, why = edit.available(cfg)
        return {"available": ok, "model": cfg.models.get("edit", "")} if ok else {"available": False, "reason": why}

    @api.post("/api/edit", tags=["images"])
    def edit_run(image: Annotated[str, Body()], prompt: Annotated[str, Body()]):
        """A picture (data:image/... URL) and what to change ("make the sky purple") -> the edited picture (base64
        PNG). About 50 s on a MacBook Air M4."""
        b64, ms, name = edit.edit_b64(cfg, image, prompt)
        return {"image_b64": b64, "ms": ms, "model": name}

    # ---------- 👂 hands-free: the wake word (kit/wake.py), heard on this machine ----------
    @api.get("/api/wake", tags=["voice"])
    def wake_status():
        """Whether 👂 hands-free can wait for "Hey Jarvis", and if not, why (it then sends every question it hears)."""
        return wake.status()

    @api.websocket("/api/wake")
    async def wake_socket(ws: WebSocket):
        client = ws.client.host if ws.client else ""
        refusal = socket_refusal(access, client, ws.headers, ws.cookies)
        if refusal:
            await ws.close(code=1008, reason=refusal[:120])
            return
        await ws.accept()
        await wake.serve(ws)
        with contextlib.suppress(RuntimeError):  # the browser may already be gone
            await ws.close()

    # ---------- performance page (web/performance.html, kit/perf.py) ----------
    @api.get("/api/perf", tags=["performance"])
    def perf_page():
        """Lemonade's counters, every runtime with its state here, the hardware and the chat models to compare."""
        out = {"live": perf.live(cfg), "runtimes": perf.runtimes(cfg), "hardware": llm.hardware(cfg), "models": []}
        try:
            out["models"] = perf.chat_models(cfg)
        except llm.LemonadeError as e:
            out["error"] = str(e)
        return out

    @api.get("/api/perf/live", tags=["performance"])
    def perf_live():
        return perf.live(cfg)

    @api.post("/api/perf/bench", tags=["performance"])
    def perf_bench(model: Annotated[str, Body()], prompt: Annotated[str, Body()]):
        """Load `model`, then answer `prompt` (up to 160 tokens): speed, first token, device. One model per call."""
        return perf.bench(cfg, model, prompt)

    # ---------- benchmark page (web/bench.html, kit/bench.py) ----------
    @api.get("/api/bench", tags=["benchmark"])
    def bench_page():
        """The tasks, the downloaded chat models (ticked: the profile's bench list + chat model) and the leaderboard."""
        return bench.page(cfg)

    @api.post("/api/bench/warm", tags=["benchmark"])
    def bench_warm(model: Annotated[str, Body()], run: Annotated[str | None, Body()] = None):
        """Load `model` (timed apart). Without `run`, starts a new run and returns its id."""
        return bench.warm(cfg, model, run)

    @api.post("/api/bench/task", tags=["benchmark"])
    def bench_task(model: Annotated[str, Body()], task: Annotated[str, Body()], run: Annotated[str, Body()]):
        """One task on one model, graded by code and saved to runs/bench/<run>.jsonl."""
        return bench.run_task(cfg, model, task, run)

    @api.get("/api/bench/results", tags=["benchmark"])
    def bench_results():
        return bench.leaderboard(cfg)

    @api.delete("/api/bench/results", tags=["benchmark"])
    def bench_clear():
        return {"deleted_runs": bench.clear(cfg)}

    # ---------- Lemonade's router (kit/router.py): one model name that picks a model per prompt ----------
    @api.get("/api/router", tags=["router"])
    def router_status():
        return router.status(cfg)

    @api.post("/api/router/register", tags=["router"])
    def router_register():
        """Register or update user.Kit-Router in Lemonade from the profile's routes. Downloads nothing."""
        return router.register(cfg)

    @api.post("/api/router/explain", tags=["router"])
    def router_explain(prompt: Annotated[str, Body(embed=True)]):
        """Which model Lemonade's router would pick for `prompt`, and why (rule, topic scores). Answers nothing."""
        return router.explain(cfg, prompt)

    @api.post("/api/router/keywords", tags=["router"])
    def router_keywords(
        prompt: Annotated[str, Body()],
        rule: Annotated[str | None, Body()] = None,
        groups: Annotated[list[str] | None, Body()] = None,
    ):
        """The words in `prompt` that pulled the routing, each with a 0-1 score: a keyword of the winning `rule`
        (1.0), or the embed model's similarity to that rule's topic, or to the description of a skill group the agent
        picked (`groups`; none given = all). Answers nothing."""
        docs = homebase.group_docs(cfg.root)
        if groups is not None:
            docs = {g: d for g, d in docs.items() if g in groups}
        return router.keywords(cfg, prompt, docs, rule=rule)

    @api.get("/api/models")
    def models():
        out = {"profile": cfg.models, "available": []}
        try:
            out["available"] = sorted(llm.downloaded_models(cfg))
        except llm.LemonadeError as e:
            out["error"] = str(e)
        return out

    @api.post("/api/playground")
    def playground_run(req: PlaygroundRequest):
        app = load_app(cfg.root, req.app)
        run_req = RunRequest(input=req.input, image=req.image, session=req.session)
        return playground.run_pair(cfg, app, run_req, req.a, req.b, playground.log_path(cfg))

    @api.get("/api/playground/log")
    def playground_log(limit: int = 50):
        return {"entries": playground.read_log(playground.log_path(cfg), limit=max(1, min(limit, 500)))}

    # ---------- homebase (apps/homebase): the tool wall and the inbox feed ----------
    @api.get("/api/homebase/tools", tags=["homebase"])
    def homebase_tools():
        """Every homebase tool {name, group, description}, read from apps/homebase/skills/*.py."""
        return {"tools": homebase.tools(cfg.root)}

    @api.get("/api/homebase/feed", tags=["homebase"])
    def homebase_feed(limit: int = 50):
        """The newest action cards from apps/homebase/sandbox/feed.jsonl (newest first)."""
        return {"cards": homebase.feed(cfg.root, max(1, min(limit, 500)))}

    @api.get("/api/homebase/trust", tags=["homebase"])
    def homebase_trust():
        return homebase.trust_status(cfg)

    @api.post("/api/homebase/feed/{card_id}/actions/{index}", tags=["homebase"])
    def homebase_feed_action(card_id: str, index: int, request: Request):
        if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
            raise HTTPException(403, "Open Hand Picked on this computer to review this action.")
        if not access:
            local_request(request)
        return homebase.run_feed_action(cfg, card_id, index)

    @api.get("/api/homebase/demo", tags=["homebase"])
    def homebase_demo():
        """The demo reel's prompts from apps/homebase/demo.yaml."""
        return {"prompts": homebase.demo(cfg.root)}

    @api.get("/api/homebase/recording", tags=["homebase"])
    def homebase_recording():
        """The recorded every-tool demo (apps/homebase/demo-recording.json): per request the router's model, the skill
        groups, every tool call and the answer. web/routing.html replays it. Empty `runs` when nothing is recorded."""
        return homebase.recording(cfg.root)

    # ---------- homebase, the proactive part: briefing, notifications, approvals, activity, made files, uploads ----
    @api.exception_handler(homebase.Unavailable)
    async def _homebase_missing(_: Request, e: homebase.Unavailable):
        return JSONResponse({"error": str(e)}, status_code=503)

    @api.get("/api/homebase/briefing", tags=["homebase"])
    def homebase_briefing(date: str | None = None):
        """Today's (or `date`'s, YYYY-MM-DD) briefing: {date, greeting, summary, sections: [{title, items: [{text,
        source, when, priority}]}]}. 503 while apps/homebase/heartbeat.py is missing."""
        return homebase.briefing(cfg.root, date or None)

    @api.get("/api/homebase/notifications", tags=["homebase"])
    def homebase_notifications(include_acked: bool = False, limit: int = 50):
        """The heartbeat's notifications, newest first (seen ones too with include_acked=true)."""
        return {"notifications": homebase.notifications(cfg.root, max(1, min(limit, 500)), include_acked)}

    @api.post("/api/homebase/notifications/{notification_id}/ack", tags=["homebase"])
    def homebase_ack(notification_id: str):
        """Mark one notification as seen."""
        try:
            result = homebase.ack(cfg.root, notification_id)
        except LookupError as e:
            raise NotFound(f"no notification '{notification_id}'") from e
        return {"id": notification_id, "acked": True, "notification": result if isinstance(result, dict) else None}

    @api.post("/api/homebase/check", tags=["homebase"])
    def homebase_check():
        """Run the heartbeat's check now (the background one runs every homebase_check_minutes); the new
        notifications."""
        return {"notifications": homebase.run_check(cfg.root)}

    @api.get("/api/homebase/approvals", tags=["homebase"])
    def homebase_approvals():
        """Actions the agent prepared that wait for a yes or no: [{id, tool, args, summary, destination, recipients,
        content, status, created}]."""
        return {"approvals": homebase.approvals(cfg.root)}

    @api.post("/api/homebase/approvals/{approval_id}", tags=["homebase"])
    def homebase_decide(
        approval_id: str,
        approve: Annotated[bool, Body(embed=True)],
        override: Annotated[bool, Body(embed=True)] = False,
    ):
        """Approve ({"approve": true}) or reject one pending action. An action the check held for review
        (status needs_review) runs only with {"approve": true, "override": true}."""
        try:
            return homebase.decide(cfg.root, approval_id, approve, cfg=cfg, override=override)
        except LookupError as e:
            raise NotFound(f"no pending approval '{approval_id}'") from e

    @api.get("/api/homebase/activity", tags=["homebase"])
    def homebase_activity(limit: int = 50):
        """What the agent did lately: its tool calls and checks, newest first."""
        return {"events": homebase.activity(cfg, max(1, min(limit, 500)))}

    @api.get("/api/homebase/made", tags=["homebase"])
    def homebase_made():
        """Files the agent wrote for you (sandbox/outbox, sandbox/out), newest first: [{path, kind:
        qr|ics|eml|md|csv|png|other, size, modified}]."""
        return {"files": homebase.made(cfg.root)}

    @api.get("/api/homebase/made/{path:path}", tags=["homebase"])
    def homebase_made_file(path: str, download: bool = False):
        """One made file (`path` as /api/homebase/made lists it). Pictures, PDFs and text show in the browser;
        anything else downloads."""
        file = homebase.made_file(cfg.root, path)
        media, inline = homebase.media_type(file)
        return FileResponse(
            file,
            media_type=media,
            filename=file.name,
            content_disposition_type="inline" if inline and not download else "attachment",
            headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
        )

    @api.post("/api/homebase/inbox", tags=["homebase"])
    async def homebase_inbox(files: list[UploadFile]):
        """Add photos or files to Homebase's inbox (sandbox/inbox/), e.g. from a phone in LAN mode. At most 20 MB
        each; names are cleaned and never overwrite a file."""
        saved, errors = [], {}
        for i, f in enumerate(files):
            label = f.filename or f"file {i + 1}"
            if f.size is not None and f.size > homebase.UPLOAD_MAX_BYTES:
                errors[label] = f"{label} is over the {homebase.UPLOAD_MAX_BYTES // (1024 * 1024)} MB limit"
                continue
            chunks = iter(lambda f=f: f.file.read(1024 * 1024), b"")
            try:
                saved.append(await run_in_threadpool(homebase.save_upload, cfg.root, f.filename or "upload", chunks))
            except ValueError as e:
                errors[label] = str(e)
        return {"saved": saved, "errors": errors}

    api.include_router(pool.router(cfg))  # /api/pool/*: Wind's background agents, tiles and decisions
    if WEB_DIR.is_dir():

        @api.get("/", include_in_schema=False)
        def start_page():
            """Open Hand Picked directly; other apps use the generic app view."""
            page = "homebase.html" if cfg.app == "homebase" else "index.html"
            return FileResponse(WEB_DIR / page, headers={"Cache-Control": "no-cache"})

        api.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return api
