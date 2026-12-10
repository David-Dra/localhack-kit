"""kit/ocr.py: regions, CTC decoding, reading order and skew with numpy only; the pipeline with fake ONNX sessions;
and, when setup has fetched the real PP-OCRv5 models (models/ppocr/), a real read of rendered text."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from conftest import make_app
from kit import ocr, toolbox
from kit.apps import RunRequest, load_app

REAL = Path(__file__).resolve().parents[1] / "models" / "ppocr"


# ---------- pieces ----------
def test_regions_are_8_connected_with_their_own_mean():
    mask = np.zeros((10, 20), bool)
    mask[1:3, 1:6] = True  # a block
    mask[3, 6] = True  # touches it diagonally: same region
    mask[6:9, 12:18] = True  # another
    prob = mask * 0.9
    found = sorted(ocr.regions(mask, prob))
    assert [b for b, _ in found] == [(1, 1, 6, 3), (12, 6, 17, 8)]
    assert all(abs(score - 0.9) < 1e-6 for _, score in found)


def test_ctc_decoding_merges_repeats_and_drops_blanks():
    charset = ["", "H", "i", "!", " "]
    steps = [1, 1, 0, 2, 2, 0, 0, 2, 3]  # H H _ i i _ _ i !  ->  "Hii!"
    probs = np.full((len(steps), len(charset)), 0.01)
    probs[np.arange(len(steps)), steps] = 0.95
    text, score = ocr.decode(probs, charset)
    assert text == "Hii!" and abs(score - 0.95) < 1e-6
    assert ocr.decode(np.eye(5)[[0, 0]], charset) == ("", 0.0)


def test_reading_order_rows_then_left_to_right():
    lines = [
        ocr.Line("world", 0.9, (120, 12, 200, 40)),
        ocr.Line("Total", 0.9, (10, 60, 80, 88)),
        ocr.Line("Hello", 0.9, (10, 10, 100, 38)),
        ocr.Line("4,40", 0.9, (300, 62, 360, 90)),
    ]
    assert ocr.as_text(lines) == "Hello  world\nTotal  4,40"


def test_skew_of_a_slanted_line():
    mask = np.zeros((120, 400), bool)
    for x in range(20, 380):
        y = int(40 + x * np.tan(np.radians(3)))
        mask[y : y + 10, x] = True
    found = ocr.regions(mask, mask * 1.0)
    assert abs(ocr.skew(mask, found) + 3) < 0.3  # sloping down to the right = clockwise = negative
    assert ocr.skew(mask, []) == 0.0


# ---------- the pipeline, with fake models ----------
class FakeSession:
    def __init__(self, kind):
        self.kind = kind

    def run(self, _, feeds):
        x = feeds["x"]
        if self.kind == "det":  # one "text line" in the middle of the map
            prob = np.zeros((1, 1, *x.shape[2:]), np.float32)
            h, w = x.shape[2:]
            prob[0, 0, h // 3 : h // 3 + 12, w // 8 : w // 2] = 0.95
            return [prob]
        steps = [1, 0, 2]  # "Hi"
        out = np.full((x.shape[0], len(steps), 5), 0.01, np.float32)
        out[:, np.arange(3), steps] = 0.97
        return [out]


@pytest.fixture
def fake_models(tmp_path, monkeypatch):
    for f in (ocr.DET, ocr.REC):
        (tmp_path / f).write_bytes(b"onnx")
    (tmp_path / ocr.REC_CONFIG).write_text("PostProcess:\n  character_dict:\n  - H\n  - i\n  - '!'\n")
    monkeypatch.setattr(ocr, "DIR", tmp_path)
    monkeypatch.setattr(ocr, "_session", lambda path: FakeSession("det" if path.endswith(ocr.DET) else "rec"))
    ocr._charset.cache_clear()
    yield tmp_path
    ocr._charset.cache_clear()


def test_missing_models_say_how_to_get_them():
    assert not ocr.available()
    with pytest.raises(ValueError, match="fetch_vendor.py ocr"):
        ocr.read(Image.new("RGB", (64, 64), "white"))


def test_read_with_fake_models(fake_models):
    lines, ms = ocr.read(Image.new("RGB", (640, 480), "white"))
    assert [b.text for b in lines] == ["Hi"] and lines[0].score > 0.9 and ms >= 0
    x0, y0, x1, y1 = lines[0].box
    assert 0 <= x0 < x1 <= 640 and 0 <= y0 < y1 <= 480


def test_read_text_tool(fake_models, cfg):
    make_app(cfg.root, "alpha")
    photo = "data:image/png;base64," + _png_b64(Image.new("RGB", (320, 240), "white"))
    ctx = toolbox.Context(cfg, load_app(cfg.root, "alpha"), RunRequest(image=photo))
    tool = next(t for t in toolbox.model_tools(ctx) if t.__name__ == "read_text")
    assert tool("photo").endswith("top to bottom:\nHi")
    assert toolbox._describe(cfg, "read_text")["needs"] is None


def test_no_read_text_tool_without_models(cfg):
    make_app(cfg.root, "alpha")
    ctx = toolbox.Context(cfg, load_app(cfg.root, "alpha"), RunRequest())
    assert "read_text" not in {t.__name__ for t in toolbox.model_tools(ctx)}
    assert "fetch_vendor.py ocr" in toolbox._describe(cfg, "read_text")["needs"]


def _png_b64(img) -> str:
    import base64
    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


# ---------- the real models (only when setup fetched them) ----------
@pytest.mark.skipif(not (REAL / ocr.DET).is_file(), reason="OCR models not fetched (scripts/fetch_vendor.py ocr)")
def test_real_models_read_rendered_text(monkeypatch):
    monkeypatch.setattr(ocr, "DIR", REAL)
    ocr._charset.cache_clear()
    img = Image.new("RGB", (900, 260), (240, 236, 226))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=44)
    draw.text((40, 40), "Prinsengracht 12", fill="black", font=font)
    draw.text((40, 140), "TOTAL EUR 11,15", fill="black", font=font)
    tilted = img.rotate(2, expand=True, fillcolor=(240, 236, 226))  # a photo is rarely straight
    for picture in (img, tilted):
        lines, _ = ocr.read(picture)
        assert ocr.as_text(lines).split("\n") == ["Prinsengracht 12", "TOTAL EUR 11,15"]
