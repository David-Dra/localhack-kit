"""🙈 Blur faces: find the faces in a photo on this machine and pixelate them, so it can be shared.

The model is YuNet (face_detection_yunet_2023mar.onnx, OpenCV Zoo, MIT, ~230 KB), fetched by setup
(scripts/fetch_vendor.py faces, Hugging Face commit and SHA-256 pinned) into models/yunet/. Nothing is downloaded at
runtime, and OpenCV itself is not needed: the decoding below is what OpenCV's FaceDetectorYN does with the model's
outputs (BGR 0..255 in; per stride 8/16/32 a score sqrt(cls * obj), a box centred on the grid cell; then NMS).

The model takes a fixed 640x640 picture and finds faces of about 10 to 300 pixels, so a photo is looked at whole
(shrunk to 320 and to 640, for close-ups) and, when it is big, in overlapping 640 tiles (for small faces in a group
photo). The output is re-encoded from pixels, so the photo's metadata (GPS position, camera) is dropped too.
"""

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from kit import cutout
from kit.config import ROOT

MODEL = ROOT / "models" / "yunet" / "face_detection_yunet_2023mar.onnx"
SIZE = 640  # the model's fixed input
STRIDES = (8, 16, 32)
MIN_SCORE = 0.5  # a missed face is worse than a blurred ear: lower than OpenCV's demo (0.6)
NMS_IOU = 0.3
TILE_FROM = 960  # photos with a long side above this (after TILE_SIDE scaling) are also read in tiles
TILE_SIDE = 2560  # photos are tiled at this long side: small faces in a group photo grow past the model's ~10 px
MAX_UPSCALE = 2.0  # (the page sends photos at 1280 px, so they are enlarged for the tiles)
TILE_OVERLAP = 160  # tiles overlap by this; a tile keeps only faces at most this big, wholly inside it
MARGIN = 0.15  # each side of a face box grown by this, to cover hair, ears and chin
BLOCKS = 8  # pixel blocks across a blurred face: too few to recognise anyone
MISSING = "the face model is not installed: run python scripts/fetch_vendor.py faces (about 230 KB)"


@dataclass
class Face:
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in the photo's pixels
    score: float


def model_path() -> Path:
    return MODEL


def available() -> bool:
    return model_path().is_file()


@lru_cache(maxsize=1)
def _session(path: str):
    import onnxruntime as ort

    return ort.InferenceSession(path, providers=["CPUExecutionProvider"])


def decode(outputs: dict[str, np.ndarray], min_score: float = MIN_SCORE) -> list[tuple[np.ndarray, float]]:
    """The model's raw outputs -> [(x0, y0, x1, y1), score] in the 640x640 input's pixels, before NMS."""
    found = []
    for stride in STRIDES:
        cols = SIZE // stride
        cls = np.clip(outputs[f"cls_{stride}"][0, :, 0], 0, 1)
        obj = np.clip(outputs[f"obj_{stride}"][0, :, 0], 0, 1)
        score = np.sqrt(cls * obj)
        keep = np.nonzero(score >= min_score)[0]
        if not len(keep):
            continue
        bbox = outputs[f"bbox_{stride}"][0, keep]
        r, c = np.divmod(keep, cols)
        cx, cy = (c + bbox[:, 0]) * stride, (r + bbox[:, 1]) * stride
        w, h = np.exp(bbox[:, 2]) * stride, np.exp(bbox[:, 3]) * stride
        boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
        found += [(b, float(s)) for b, s in zip(boxes, score[keep], strict=True)]
    return found


def nms(found: list[tuple[np.ndarray, float]], iou: float = NMS_IOU) -> list[tuple[np.ndarray, float]]:
    """Best first; drop a box that overlaps a kept one by more than `iou`, or sits mostly inside it (tiles)."""
    kept: list[tuple[np.ndarray, float]] = []
    for box, score in sorted(found, key=lambda f: -f[1]):
        area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-6)
        clash = False
        for k, _ in kept:
            iw = min(box[2], k[2]) - max(box[0], k[0])
            ih = min(box[3], k[3]) - max(box[1], k[1])
            inter = max(iw, 0) * max(ih, 0)
            k_area = (k[2] - k[0]) * (k[3] - k[1])
            if inter / (area + k_area - inter) > iou or inter / min(area, k_area) > 0.7:
                clash = True
                break
        if not clash:
            kept.append((box, score))
    return kept


@dataclass
class _View:
    piece: object  # a PIL image, at most 640x640
    scale: float  # a box b in the piece is at b / scale + offset in the photo
    offset: tuple[int, int]
    cut: tuple[float, float, float, float] | None = None  # a tile: its edges inside the photo (x0, y0, x1, y1)


def _views(img) -> list[_View]:
    """The pieces of the photo the model looks at."""
    from PIL import Image

    w, h = img.size
    views = []
    for side in (SIZE // 2, SIZE):  # the whole photo, small (close-ups) and at full model size
        s = side / max(w, h)
        small = img.resize((max(1, round(w * s)), max(1, round(h * s))), Image.Resampling.BILINEAR)
        views.append(_View(small, s, (0, 0)))
    s = min(MAX_UPSCALE, TILE_SIDE / max(w, h))
    if max(w, h) * s <= TILE_FROM:
        return views
    big = img.resize((round(w * s), round(h * s)), Image.Resampling.BICUBIC) if s != 1 else img
    step = SIZE - TILE_OVERLAP
    for ty in range(0, max(big.height - TILE_OVERLAP, 1), step):
        for tx in range(0, max(big.width - TILE_OVERLAP, 1), step):
            piece = big.crop((tx, ty, min(tx + SIZE, big.width), min(ty + SIZE, big.height)))
            inf = float("inf")
            cut = (
                0 if tx > 0 else -inf,
                0 if ty > 0 else -inf,
                piece.width if tx + SIZE < big.width else inf,
                piece.height if ty + SIZE < big.height else inf,
            )
            views.append(_View(piece, s, (round(tx / s), round(ty / s)), cut))
    return views


def _keep(box: np.ndarray, view: _View) -> bool:
    """A tile only reports small faces wholly inside it: a face its edge cuts is whole in the next tile (they overlap
    by TILE_OVERLAP), and big faces are the whole-photo views' job."""
    if box[0] >= view.piece.width or box[1] >= view.piece.height:
        return False  # in the black padding
    if view.cut is None:
        return True
    near = 2
    inside = (
        box[0] > view.cut[0] + near
        and box[1] > view.cut[1] + near
        and box[2] < view.cut[2] - near
        and box[3] < view.cut[3] - near
    )
    return inside and max(box[2] - box[0], box[3] - box[1]) <= TILE_OVERLAP


def detect(img, min_score: float = MIN_SCORE) -> list[Face]:
    """The faces in an RGB PIL image, best first."""
    from PIL import Image

    if not available():
        raise ValueError(MISSING)
    session = _session(str(model_path()))
    names = [o.name for o in session.get_outputs()]
    found = []
    for view in _views(img):
        canvas = Image.new("RGB", (SIZE, SIZE))  # the rest of the 640x640 input stays black
        canvas.paste(view.piece, (0, 0))
        bgr = np.asarray(canvas, dtype=np.float32)[:, :, ::-1]
        out = dict(zip(names, session.run(None, {"input": bgr.transpose(2, 0, 1)[None].copy()}), strict=True))
        x, y = view.offset
        for box, score in decode(out, min_score):
            if _keep(box, view):
                found.append((box / view.scale + np.array([x, y, x, y]), score))
    w, h = img.size
    faces = []
    for box, score in nms(found):
        x0, y0, x1, y1 = (int(round(v)) for v in box)
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, w), min(y1, h)
        if x1 - x0 >= 4 and y1 - y0 >= 4:
            faces.append(Face((x0, y0, x1, y1), round(score, 3)))
    return faces


def pixelate(img, faces: list[Face]):
    """A copy of the image with each face (and MARGIN around it) turned into BLOCKS coarse blocks."""
    from PIL import Image

    out = img.copy()
    w, h = img.size
    for f in faces:
        x0, y0, x1, y1 = f.box
        mx, my = (x1 - x0) * MARGIN, (y1 - y0) * MARGIN
        box = (max(int(x0 - mx), 0), max(int(y0 - my), 0), min(int(x1 + mx), w), min(int(y1 + my), h))
        region = out.crop(box)
        bw = BLOCKS
        bh = max(1, round(BLOCKS * region.height / max(region.width, 1)))
        out.paste(region.resize((bw, bh), Image.Resampling.BOX).resize(region.size, Image.Resampling.NEAREST), box)
    return out


def blur_faces(data: bytes) -> tuple[bytes, int, int]:
    """(PNG with the faces pixelated, how many faces, ms) for an image file's bytes."""
    t0 = time.perf_counter()
    img = cutout._image(data)  # size limits, EXIF rotation, RGB
    faces = detect(img)
    buf = io.BytesIO()
    pixelate(img, faces).save(buf, "PNG", optimize=True)
    return buf.getvalue(), len(faces), int((time.perf_counter() - t0) * 1000)


def blur_faces_b64(url_or_b64: str) -> tuple[str, int, int]:
    """For the API and the toolbox: a data URL or plain base64 image in, (base64 PNG, faces, ms) out."""
    s = str(url_or_b64)
    data = cutout.from_data_url(s) if s.startswith("data:") else base64.b64decode(s)
    png, n, ms = blur_faces(data)
    return base64.b64encode(png).decode("ascii"), n, ms
