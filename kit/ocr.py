"""Fast OCR on this machine: PP-OCRv5 (PaddleOCR, Apache-2.0) detection + recognition ONNX models on onnxruntime.

Text from a photo or a scanned page in about a second, with each line's box and confidence, without a vision model.
The vision model is still the one to ask what a picture *means*; this reads the letters.

Models: PaddlePaddle's own ONNX exports on Hugging Face, PP-OCRv5_mobile_det and latin_PP-OCRv5_mobile_rec (English
and the European languages with accents), fetched by setup into models/ppocr/ (scripts/fetch_vendor.py ocr,
SHA-256 pinned). Nothing is downloaded at runtime. No paddle, OpenCV or pyclipper: the steps below follow the
models' own inference.yml and PaddleOCR's DBPostProcess/CTCLabelDecode, with numpy and Pillow.
  detection   BGR, long side 960 (multiples of 32), (x/255 - mean) / std  ->  a text probability map
              threshold 0.3, connected regions, mean score >= 0.6, each box grown by area * 1.5 / perimeter
  recognition each box cropped, height 48, (x/255 - 0.5) / 0.5, padded right  ->  greedy CTC over 836 characters
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from kit.config import ROOT

DIR = ROOT / "models" / "ppocr"
DET, REC, REC_CONFIG = "PP-OCRv5_mobile_det.onnx", "latin_PP-OCRv5_mobile_rec.onnx", "latin_PP-OCRv5_mobile_rec.yml"
MISSING = "the OCR models are not installed: run python scripts/fetch_vendor.py ocr (about 13 MB)"

DET_LONG = 960
DET_MEAN, DET_STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)
DET_THRESH, BOX_THRESH, UNCLIP, MIN_SIDE = 0.3, 0.6, 1.5, 3
REC_H, REC_MIN_W, REC_MAX_W, REC_BATCH = 48, 320, 3200, 8
MAX_BOXES = 300


@dataclass
class Line:
    text: str
    score: float  # mean character confidence, 0..1
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in the image's pixels


def models_dir() -> Path:
    return DIR


def available() -> bool:
    d = models_dir()
    return all((d / f).is_file() for f in (DET, REC, REC_CONFIG))


@lru_cache(maxsize=2)
def _session(path: str):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 3  # the Paddle export leaves unused initializers: ort warns about each one
    return ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def _charset(path: str) -> list[str]:
    import yaml

    chars = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["PostProcess"]["character_dict"]
    return ["", *[str(c) for c in chars], " "]  # index 0 is CTC's blank; PaddleOCR appends the space


# ---------- detection ----------
def _det_input(rgb: np.ndarray) -> tuple[np.ndarray, float, float]:
    from PIL import Image

    h, w = rgb.shape[:2]
    scale = min(1.0, DET_LONG / max(h, w))
    nh, nw = (max(32, int(round(h * scale / 32)) * 32), max(32, int(round(w * scale / 32)) * 32))
    small = np.asarray(Image.fromarray(rgb).resize((nw, nh), Image.BILINEAR), np.float32)[:, :, ::-1]  # BGR
    x = ((small / 255.0 - DET_MEAN) / DET_STD).transpose(2, 0, 1)[None]
    return np.ascontiguousarray(x, np.float32), h / nh, w / nw


def _runs(row: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate(([0], row.view(np.int8), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True))  # [start, end)


def regions(mask: np.ndarray, prob: np.ndarray | None = None) -> list[tuple[tuple[int, int, int, int], float]]:
    """(bounding box (x0, y0, x1, y1, inclusive), mean of `prob` over the region's own pixels) for each
    8-connected True region, from runs per row. Scoring the pixels rather than the box keeps slightly slanted lines,
    whose upright box is mostly background (DB scores a rotated rectangle; there is no OpenCV here)."""
    parent: list[int] = []
    boxes: list[list[int]] = []
    sums: list[float] = []

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    prev: list[tuple[int, int, int]] = []  # (start, end, run id) of the row above
    for y in range(mask.shape[0]):
        cur = []
        for s, e in _runs(mask[y]):
            rid = len(parent)
            parent.append(rid)
            boxes.append([s, y, e - 1, y])
            sums.append(float(prob[y, s:e].sum()) if prob is not None else float(e - s))
            for ps, pe, pid in prev:
                if ps <= e and s <= pe:  # overlapping or touching diagonally
                    a, b = find(rid), find(pid)
                    if a != b:
                        parent[a] = b
            cur.append((s, e, rid))
        prev = cur
    merged: dict[int, list[float]] = {}
    for i, (x0, y0, x1, y1) in enumerate(boxes):
        r = find(i)
        m = merged.setdefault(r, [x0, y0, x1, y1, 0.0, 0])
        m[0], m[1], m[2], m[3] = min(m[0], x0), min(m[1], y0), max(m[2], x1), max(m[3], y1)
        m[4] += sums[i]
        m[5] += x1 - x0 + 1
    return [((int(m[0]), int(m[1]), int(m[2]), int(m[3])), m[4] / m[5]) for m in merged.values()]


def skew(mask: np.ndarray, found: list[tuple[tuple[int, int, int, int], float]]) -> float:
    """The page's tilt in degrees (counter-clockwise positive), the median over long text lines: a straight line
    through each line's per-column centre. 0 when there are no long lines."""
    angles = []
    for (x0, y0, x1, y1), _ in found:
        if x1 - x0 < 40 or x1 - x0 < 4 * (y1 - y0):
            continue
        sub = mask[y0 : y1 + 1, x0 : x1 + 1]
        cols = sub.sum(0)
        xs = np.flatnonzero(cols)
        if len(xs) < 20:
            continue
        ys = (sub * np.arange(sub.shape[0])[:, None]).sum(0)[xs] / cols[xs]
        angles.append(np.degrees(np.arctan(np.polyfit(xs, ys, 1)[0])))
    return float(-np.median(angles)) if angles else 0.0


def _prob(rgb: np.ndarray) -> tuple[np.ndarray, float, float]:
    x, sy, sx = _det_input(rgb)
    return _session(str(models_dir() / DET)).run(None, {"x": x})[0][0, 0], sy, sx


def straighten(rgb: np.ndarray) -> np.ndarray:
    """The image turned so its text lines are level (a photo is rarely taken straight). Long slanted lines
    otherwise get cut out as a tall box and squashed (PaddleOCR crops rotated boxes with OpenCV instead)."""
    from PIL import Image

    prob, _, _ = _prob(rgb)
    mask = prob > DET_THRESH
    angle = skew(mask, regions(mask, prob))
    if abs(angle) < 0.3 or abs(angle) > 20:
        return rgb
    fill = tuple(int(v) for v in np.median(rgb.reshape(-1, 3), axis=0))  # the page colour
    return np.asarray(Image.fromarray(rgb).rotate(-angle, Image.BICUBIC, expand=True, fillcolor=fill))


def detect(rgb: np.ndarray) -> list[tuple[int, int, int, int]]:
    prob, sy, sx = _prob(rgb)
    h, w = rgb.shape[:2]
    found = []
    for (x0, y0, x1, y1), score in regions(prob > DET_THRESH, prob):
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if min(bw, bh) < MIN_SIDE or score < BOX_THRESH:
            continue
        grow = bw * bh * UNCLIP / (2 * (bw + bh))  # DB's unclip distance for a rectangle
        box = (
            max(0, int((x0 - grow) * sx)),
            max(0, int((y0 - grow) * sy)),
            min(w, int(np.ceil((x1 + 1 + grow) * sx))),
            min(h, int(np.ceil((y1 + 1 + grow) * sy))),
        )
        if box[2] - box[0] >= MIN_SIDE and box[3] - box[1] >= MIN_SIDE:
            found.append(box)
    return found[:MAX_BOXES]


# ---------- recognition ----------
def _rec_input(crops: list[np.ndarray]) -> np.ndarray:
    from PIL import Image

    width = min(REC_MAX_W, max(REC_MIN_W, *(int(np.ceil(REC_H * c.shape[1] / c.shape[0])) for c in crops)))
    batch = np.zeros((len(crops), 3, REC_H, width), np.float32)
    for i, c in enumerate(crops):
        w = min(width, int(np.ceil(REC_H * c.shape[1] / c.shape[0])))
        img = np.asarray(Image.fromarray(c).resize((w, REC_H), Image.BILINEAR), np.float32)[:, :, ::-1]  # BGR
        batch[i, :, :, :w] = ((img / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)
    return batch


def decode(probs: np.ndarray, charset: list[str]) -> tuple[str, float]:
    """Greedy CTC: the best character per step, repeats merged, blanks dropped."""
    best, conf = probs.argmax(-1), probs.max(-1)
    keep = (best != 0) & np.concatenate(([True], best[1:] != best[:-1]))
    text = "".join(charset[i] for i in best[keep] if i < len(charset))
    return text.strip(), float(conf[keep].mean()) if keep.any() else 0.0


def recognize(rgb: np.ndarray, boxes: list[tuple[int, int, int, int]]) -> list[Line]:
    charset = _charset(str(models_dir() / REC_CONFIG))
    session = _session(str(models_dir() / REC))
    crops = []
    for x0, y0, x1, y1 in boxes:
        c = rgb[y0:y1, x0:x1]
        crops.append(np.ascontiguousarray(np.rot90(c)) if c.shape[0] >= 1.5 * c.shape[1] else c)  # vertical text
    order = sorted(range(len(crops)), key=lambda i: crops[i].shape[1] / crops[i].shape[0])  # similar widths batch
    lines: dict[int, Line] = {}
    for at in range(0, len(order), REC_BATCH):
        ids = order[at : at + REC_BATCH]
        out = session.run(None, {"x": _rec_input([crops[i] for i in ids])})[0]
        for i, probs in zip(ids, out, strict=True):
            text, score = decode(probs, charset)
            lines[i] = Line(text, score, boxes[i])
    return [lines[i] for i in range(len(boxes))]


# ---------- reading order ----------
def in_order(lines: list[Line]) -> list[list[Line]]:
    """Rows top to bottom (boxes that share most of their height), each left to right."""
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda b: (b.box[1] + b.box[3]) / 2):
        y0, y1 = line.box[1], line.box[3]
        if rows:
            r0, r1 = min(b.box[1] for b in rows[-1]), max(b.box[3] for b in rows[-1])
            if min(y1, r1) - max(y0, r0) > 0.5 * min(y1 - y0, r1 - r0):
                rows[-1].append(line)
                continue
        rows.append([line])
    return [sorted(r, key=lambda b: b.box[0]) for r in rows]


def as_text(lines: list[Line]) -> str:
    return "\n".join("  ".join(b.text for b in row) for row in in_order(lines))


def read(image) -> tuple[list[Line], int]:
    """(lines with text, milliseconds) for a PIL image. Lines with no letters are dropped."""
    if not available():
        raise ValueError(MISSING)
    t0 = time.perf_counter()
    rgb = straighten(np.asarray(image.convert("RGB")))  # boxes are in the straightened image's pixels
    found = [b for b in recognize(rgb, detect(rgb)) if b.text]
    return found, int((time.perf_counter() - t0) * 1000)


def read_data_url(url_or_b64: str) -> tuple[str, float, int]:
    """(text in reading order, mean confidence, ms) for a photo on a request (data URL) or a drawn picture
    (plain base64 PNG). Size limits and EXIF rotation as for the cut-out."""
    import base64

    from kit import cutout

    s = str(url_or_b64)
    data = cutout.from_data_url(s) if s.startswith("data:") else base64.b64decode(s)
    lines, ms = read(cutout._image(data))
    score = float(np.mean([b.score for b in lines])) if lines else 0.0
    return as_text(lines), score, ms
