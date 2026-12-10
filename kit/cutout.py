"""✂ Cut-out: remove the background of a photo on this machine, as a transparent PNG.

The model is IS-Net (DIS, "isnet-general-use", Apache-2.0) as published by rembg, fetched by setup
(scripts/fetch_vendor.py cutout, SHA-256 pinned; it also matches the md5 rembg pins) into models/rembg/. Nothing is
downloaded at runtime. The `rembg` package itself is not used: it pulls numba, scikit-image, scipy and OpenCV for
features the kit doesn't need. These are rembg's steps for this model (rembg/sessions/dis_general_use.py, MIT):
RGB resized to 1024x1024, scaled to 0..1 by the brightest value and shifted by -0.5, the model's first output
min-max scaled to a 0..255 mask, resized back and used as the alpha channel.
"""

from __future__ import annotations

import base64
import io
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

from kit.config import ROOT

MODEL = ROOT / "models" / "rembg" / "isnet-general-use.onnx"
SIZE = 1024
MAX_PIXELS = 40_000_000  # refuse anything bigger than ~40 MP (a 12 MP phone photo is fine)
MAX_BYTES = 25 * 1024 * 1024


def model_path() -> Path:
    return MODEL


def available() -> bool:
    return model_path().is_file()


MISSING = "the cut-out model is not installed: run python scripts/fetch_vendor.py cutout (about 180 MB)"


@lru_cache(maxsize=1)
def _session(path: str):
    import onnxruntime as ort

    return ort.InferenceSession(path, providers=["CPUExecutionProvider"])


def _image(data: bytes):
    from PIL import Image, ImageOps

    if len(data) > MAX_BYTES:
        raise ValueError(f"image too large ({len(data) // 1_000_000} MB, at most {MAX_BYTES // 1_000_000} MB)")
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:  # noqa: BLE001 - PIL raises many kinds for a bad file
        raise ValueError(f"not an image this kit can read ({type(e).__name__})") from None
    return ImageOps.exif_transpose(img).convert("RGB")  # phone photos: upright, as they are shown


def mask(img) -> np.ndarray:
    """The foreground mask (0..255, uint8) at the image's size."""
    from PIL import Image

    if not available():
        raise ValueError(MISSING)
    session = _session(str(model_path()))
    small = np.asarray(img.resize((SIZE, SIZE), Image.Resampling.LANCZOS), dtype=np.float32)
    x = (small / max(float(small.max()), 1e-6) - 0.5).transpose(2, 0, 1)[None, ...]
    pred = session.run(None, {session.get_inputs()[0].name: x.astype(np.float32)})[0][0, 0]
    lo, hi = float(pred.min()), float(pred.max())
    pred = (pred - lo) / (hi - lo) if hi > lo else np.zeros_like(pred)
    m = Image.fromarray((pred * 255).astype(np.uint8), mode="L").resize(img.size, Image.Resampling.LANCZOS)
    return np.asarray(m)


def cut_out(data: bytes) -> tuple[bytes, int]:
    """(transparent PNG, ms) for an image file's bytes."""
    from PIL import Image

    t0 = time.perf_counter()
    img = _image(data)
    rgba = img.convert("RGBA")
    rgba.putalpha(Image.fromarray(mask(img), mode="L"))
    out = io.BytesIO()
    rgba.save(out, "PNG", optimize=True)
    return out.getvalue(), int((time.perf_counter() - t0) * 1000)


def from_data_url(url: str) -> bytes:
    head, _, b64 = str(url).partition(",")
    if not head.startswith("data:image/") or ";base64" not in head:
        raise ValueError("send the image as a data:image/...;base64 URL")
    try:
        return base64.b64decode(b64, validate=True)
    except ValueError:
        raise ValueError("the image is not valid base64") from None


def cut_out_b64(url_or_b64: str) -> tuple[str, int]:
    """For the API and the toolbox: a data URL or plain base64 PNG in, base64 PNG out."""
    s = str(url_or_b64)
    data = from_data_url(s) if s.startswith("data:") else base64.b64decode(s)
    png, ms = cut_out(data)
    return base64.b64encode(png).decode("ascii"), ms
