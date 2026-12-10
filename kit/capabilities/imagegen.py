"""imagegen: the app's prompt (with the user's text in {{input}}) in, one generated image out.

The image comes back as base64 PNG in data["image_b64"]; the page shows it as an <img> for any app. On the Mac
SD-Turbo makes a 512x512 image in 4 steps; the first call also loads the model, so expect ~20 s.
"""

from __future__ import annotations

import time

from kit import llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render

DEFAULT_SIZE = "512x512"


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    if not req.input.strip():
        raise ValueError("describe the image you want first")
    prompt = render(app.dir, req.prompt, input=req.input.strip()).strip()
    name = llm.model_for(cfg, "image", req.model)
    size = str(app.options.get("image_size", DEFAULT_SIZE))
    t0 = time.perf_counter()
    with llm.calling(cfg, name):
        resp = llm.client(cfg).images.generate(
            model=name, prompt=prompt, size=size, response_format="b64_json", extra_body=cfg.options_for(name) or None
        )
    ms = int((time.perf_counter() - t0) * 1000)
    b64 = resp.data[0].b64_json if resp.data else None
    if not b64:
        raise llm.LemonadeError(f"Lemonade returned no image for model '{name}'. Check `lemonade status` and retry.")
    return llm.Result(text=prompt, ms=ms, model=name, data={"image_b64": b64})
