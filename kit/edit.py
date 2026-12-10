"""✏️ Edit a picture: a picture and an instruction ("make the sky purple") in, the changed picture out.

The edit model (profile role `edit`, e.g. Flux-2-Klein-4B through Lemonade's /images/edits) runs on this machine.
The picture is made upright and scaled to at most MAX_PIXELS first: the edit's time grows with its area (on a
MacBook Air M4, about 50 s at 512x512). The result is re-saved without the PNG text Lemonade writes into it (the
prompt and settings), so a downloaded picture carries no hidden text.
"""

from __future__ import annotations

import base64
import io
import math

from kit import cutout, llm
from kit.config import Config

MAX_PIXELS = 512 * 512
STEP = 16  # the edit model works in 16-pixel blocks
MAX_PROMPT = 500


def available(cfg: Config) -> tuple[bool, str]:
    """(usable, why not): an edit model is set in the profile and downloaded."""
    name = cfg.models.get("edit", "")
    if not name:
        return False, f"no edit model set: add `edit: <model>` under models in profiles/{cfg.profile}.yaml"
    try:
        have = llm.downloaded_models(cfg)
    except llm.LemonadeError as e:
        return False, str(e)
    if name not in have:
        return False, f"the edit model {name} is not downloaded yet: run the setup script before the event"
    return True, ""


def fit(width: int, height: int, max_pixels: int = MAX_PIXELS) -> tuple[int, int]:
    """The size to edit at: the same shape, at most max_pixels, both sides a multiple of STEP."""
    scale = min(1.0, math.sqrt(max_pixels / max(1, width * height)))
    w = max(STEP, int(width * scale) // STEP * STEP)
    h = max(STEP, int(height * scale) // STEP * STEP)
    return w, h


def _decode(image: str) -> bytes:
    """A data:image/... URL or bare base64 PNG (pictures the kit made) -> the file's bytes."""
    image = str(image)
    if image.startswith("data:"):
        return cutout.from_data_url(image)
    try:
        return base64.b64decode(image, validate=True)
    except ValueError:
        raise ValueError("send the picture as a data:image/...;base64 URL") from None


def prepare(data: bytes) -> tuple[bytes, str]:
    """(PNG at the edit size, "WxH") for an image file's bytes."""
    from PIL import Image

    img = cutout._image(data)  # size limits, readable check, upright like on screen, RGB
    w, h = fit(*img.size)
    if (w, h) != img.size:
        img = img.resize((w, h), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue(), f"{w}x{h}"


def _clean(b64: str) -> str:
    """The same picture without PNG text chunks (Lemonade writes the prompt and settings into them)."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        img.load()
    except Exception:  # noqa: BLE001 - not a PNG PIL can read: return it as it came
        return b64
    out = io.BytesIO()
    img.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def edit_b64(cfg: Config, image: str, instruction: str, model: str | None = None) -> tuple[str, int, str]:
    """(edited picture as base64 PNG, ms, model) for a picture and what to change in it."""
    instruction = " ".join(str(instruction).split())[:MAX_PROMPT]
    if not instruction:
        raise ValueError("say what to change, e.g. 'make the sky purple'")
    png, size = prepare(_decode(image))
    b64, ms, name = llm.edit_image(cfg, png, instruction, size, model)
    return _clean(b64), ms, name
