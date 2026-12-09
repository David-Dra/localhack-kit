"""FastAPI app: JSON API under /api, the static page from web/ at /."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from kit import capabilities, llm, playground
from kit.apps import NotFound, RunRequest, list_apps, load_app
from kit.config import ROOT, Config
from kit.playground import Variant

WEB_DIR = ROOT / "web"


@dataclass
class PlaygroundRequest:
    app: str
    input: str = ""
    image: str | None = None
    session: str = "default"
    a: Variant = field(default_factory=Variant)
    b: Variant = field(default_factory=Variant)


def create_app(cfg: Config) -> FastAPI:
    api = FastAPI(title="localhack-kit", docs_url="/api/docs", openapi_url="/api/openapi.json")
    api.state.cfg = cfg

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
        out = {"lemonade": False, "url": cfg.lemonade_url, "profile": cfg.profile, "models": cfg.models, "models_missing": []}
        try:
            have = set(llm.downloaded_models(cfg))
        except llm.LemonadeError as e:
            out["error"] = str(e)
            return out
        out["lemonade"] = True
        out["models_missing"] = sorted({m for m in cfg.models.values() if m and m not in have})
        return out

    @api.get("/api/apps")
    def apps():
        return {"default": cfg.app, "profile": cfg.profile, "apps": [a.public() for a in list_apps(cfg.root)]}

    @api.get("/api/apps/{name}")
    def app_info(name: str):
        return load_app(cfg.root, name).public()

    @api.post("/api/apps/{name}/run")
    def run(name: str, req: RunRequest):
        app = load_app(cfg.root, name)
        return asdict(capabilities.run(cfg, app, req))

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

    if WEB_DIR.is_dir():
        api.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return api
