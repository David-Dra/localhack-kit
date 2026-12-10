"""kit/faces.py: YuNet decoding, NMS, tiling and pixelation with numpy only; the pipeline, API and tool with a fake
ONNX session; and, when setup has fetched the real model (models/yunet/), a real run on faces drawn with Pillow."""

import base64
import io
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter

from conftest import make_app
from kit import faces, toolbox
from kit.apps import RunRequest, load_app
from kit.server import create_app

REAL = Path(__file__).resolve().parents[1] / "models" / "yunet" / "face_detection_yunet_2023mar.onnx"


def outputs(face: tuple[int, int, int, float] | None = None) -> dict[str, np.ndarray]:
    """Raw model outputs with nothing found, or one face: (cell row, cell col, size in px, score) at stride 8."""
    out = {}
    for s in faces.STRIDES:
        n = (faces.SIZE // s) ** 2
        out |= {f"cls_{s}": np.zeros((1, n, 1)), f"obj_{s}": np.zeros((1, n, 1)), f"bbox_{s}": np.zeros((1, n, 4))}
    if face:
        r, c, size, score = face
        i = r * (faces.SIZE // 8) + c
        out["cls_8"][0, i, 0] = out["obj_8"][0, i, 0] = score
        out["bbox_8"][0, i] = (0.5, 0.5, np.log(size / 8), np.log(size / 8))
    return out


# ---------- pieces ----------
def test_decode_puts_the_box_on_its_grid_cell():
    (box, score), *rest = faces.decode(outputs((10, 20, 40, 0.9)))
    assert not rest and score == pytest.approx(0.9)
    assert box == pytest.approx([20.5 * 8 - 20, 10.5 * 8 - 20, 20.5 * 8 + 20, 10.5 * 8 + 20])
    assert faces.decode(outputs((10, 20, 40, 0.4))) == []  # under MIN_SCORE


def test_nms_keeps_the_best_of_overlapping_or_nested_boxes():
    a, b = np.array([0, 0, 100, 100.0]), np.array([10, 10, 110, 110.0])
    inner, far = np.array([20, 20, 60, 60.0]), np.array([300, 300, 340, 340.0])
    kept = faces.nms([(b, 0.7), (a, 0.9), (inner, 0.8), (far, 0.6)])
    assert [s for _, s in kept] == [0.9, 0.6]


def test_small_photos_are_looked_at_whole_big_ones_also_in_tiles():
    assert [v.cut for v in faces._views(Image.new("RGB", (400, 300)))] == [None, None]
    tiles = [v for v in faces._views(Image.new("RGB", (1280, 720))) if v.cut]  # enlarged 2x for the tiles
    assert len(tiles) == 5 * 3 and all(v.scale == 2 for v in tiles)  # 2560x1440 in 640 tiles, 160 overlap
    first, last = tiles[0], tiles[-1]
    assert last.offset == (960, 480) and last.cut[2:] == (np.inf, np.inf)  # the last tiles reach the photo's edges
    assert first.offset == (0, 0) and first.cut[:2] == (-np.inf, -np.inf) and first.cut[2:] == (640, 640)
    assert faces._keep(np.array([100, 100, 200, 200.0]), first)
    assert not faces._keep(np.array([600, 100, 660, 160.0]), first)  # cut by the tile's edge: the next tile has it
    assert not faces._keep(np.array([10, 10, 300, 300.0]), first)  # too big for a tile: the whole views find it
    assert not faces._keep(np.array([700, 10, 720, 30.0]), faces._views(Image.new("RGB", (400, 300)))[1])  # padding


def test_pixelate_only_touches_the_face_and_its_margin():
    rng = np.random.default_rng(0)
    img = Image.fromarray(rng.integers(0, 255, (200, 300, 3), dtype=np.uint8))
    out = np.asarray(faces.pixelate(img, [faces.Face((100, 50, 180, 130), 0.9)]))
    before = np.asarray(img)
    face = out[50:130, 100:180].reshape(-1, 3)
    assert len(np.unique(face, axis=0)) <= faces.BLOCKS**2  # a few coarse blocks, nothing recognisable
    assert (out[:, :80] == before[:, :80]).all() and (out[150:] == before[150:]).all()


# ---------- the pipeline, with a fake model ----------
class FakeSession:
    """Finds one 60 px face in the middle of the first (whole-photo, 320 px) view."""

    def __init__(self):
        self.calls = 0

    def get_outputs(self):
        return [type("O", (), {"name": n}) for n in outputs()]

    def run(self, _, feeds):
        x = feeds["input"]
        assert x.shape == (1, 3, 640, 640) and x.dtype == np.float32
        self.calls += 1
        return list(outputs((10, 20, 60, 0.95) if self.calls == 1 else None).values())


@pytest.fixture
def fake_model(tmp_path, monkeypatch):
    model = tmp_path / "face.onnx"
    model.write_bytes(b"onnx")
    monkeypatch.setattr(faces, "MODEL", model)
    session = FakeSession()
    monkeypatch.setattr(faces, "_session", lambda path: session)
    return session


def photo_with_gps() -> bytes:
    img = Image.new("RGB", (640, 480), (200, 180, 160))
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (52.0, 22.0, 0.0)}  # GPSInfo
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_missing_model_says_how_to_get_it():
    assert not faces.available()
    with pytest.raises(ValueError, match="fetch_vendor.py faces"):
        faces.detect(Image.new("RGB", (64, 64)))


def test_blur_faces_finds_maps_back_and_drops_metadata(fake_model):
    data = photo_with_gps()
    assert Image.open(io.BytesIO(data)).getexif().get(0x8825)
    png, n, ms = faces.blur_faces(data)
    out = Image.open(io.BytesIO(png))
    assert n == 1 and ms >= 0 and out.format == "PNG" and out.size == (640, 480)
    assert not out.getexif() and "exif" not in out.info
    # the face was at (164 ± 30, 84 ± 30) in the 320 px view: x2 in the photo
    fake_model.calls = 0
    assert faces.detect(Image.new("RGB", (640, 480)))[0].box == (268, 108, 388, 228)


def test_api(fake_model, cfg):
    client = TestClient(create_app(cfg))
    assert client.get("/api/faces").json() == {"available": True}
    url = "data:image/jpeg;base64," + base64.b64encode(photo_with_gps()).decode()
    r = client.post("/api/faces", json={"image": url}).json()
    assert r["faces"] == 1 and Image.open(io.BytesIO(base64.b64decode(r["image_b64"]))).size == (640, 480)


def test_api_without_the_model(cfg):
    client = TestClient(create_app(cfg))
    assert client.get("/api/faces").json()["reason"] == faces.MISSING
    r = client.post("/api/faces", json={"image": "data:image/png;base64,AA"})
    assert r.status_code == 400 and "fetch_vendor.py faces" in r.text


def test_blur_faces_tool(fake_model, cfg):
    make_app(cfg.root, "alpha")
    url = "data:image/jpeg;base64," + base64.b64encode(photo_with_gps()).decode()
    ctx = toolbox.Context(cfg, load_app(cfg.root, "alpha"), RunRequest(image=url))
    tool = next(t for t in toolbox.model_tools(ctx) if t.__name__ == "blur_faces")
    assert tool("photo").startswith("1 face pixelated in") and len(ctx.images) == 1
    assert tool("photo").startswith("no faces found")  # the fake finds a face only on its first call
    assert len(ctx.images) == 1  # nothing new shown when nothing changed
    assert toolbox._describe(cfg, "blur_faces")["needs"] is None


def test_no_blur_faces_tool_without_the_model(cfg):
    make_app(cfg.root, "alpha")
    ctx = toolbox.Context(cfg, load_app(cfg.root, "alpha"), RunRequest(image="data:image/png;base64,AA"))
    assert "blur_faces" not in {t.__name__ for t in toolbox.model_tools(ctx)}
    assert "fetch_vendor.py faces" in toolbox._describe(cfg, "blur_faces")["needs"]


# ---------- the real model (only when setup fetched it) ----------
def drawn_face(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int) -> None:
    d.ellipse((cx - r, cy - r * 1.3, cx + r, cy + r * 1.3), fill=(224, 172, 140))
    d.ellipse((cx - r * 1.05, cy - r * 1.45, cx + r * 1.05, cy - r * 0.55), fill=(60, 40, 30))  # hair
    for ex in (-0.4, 0.4):
        d.ellipse((cx + (ex - 0.18) * r, cy - r * 0.25, cx + (ex + 0.18) * r, cy - r * 0.05), fill="white")
        d.ellipse((cx + (ex - 0.08) * r, cy - r * 0.22, cx + (ex + 0.08) * r, cy - r * 0.08), fill=(40, 30, 20))
        d.line((cx + (ex - 0.22) * r, cy - r * 0.4, cx + (ex + 0.22) * r, cy - r * 0.42), fill=(60, 40, 30), width=3)
    nose = [(cx, cy - r * 0.05), (cx - r * 0.12, cy + r * 0.35), (cx + r * 0.12, cy + r * 0.35)]
    d.polygon(nose, fill=(200, 140, 110))
    d.chord((cx - r * 0.4, cy + r * 0.35, cx + r * 0.4, cy + r * 0.75), 0, 180, fill=(170, 60, 60))


@pytest.mark.skipif(not REAL.is_file(), reason="face model not fetched (scripts/fetch_vendor.py faces)")
def test_real_model_finds_big_and_small_drawn_faces(monkeypatch):
    monkeypatch.setattr(faces, "MODEL", REAL)
    img = Image.new("RGB", (900, 600), (120, 150, 170))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 450, 900, 600), fill=(90, 110, 80))
    centres = [(220, 260, 110), (620, 300, 60), (780, 200, 25)]
    for cx, cy, r in centres:
        drawn_face(d, cx, cy, r)
    img = img.filter(ImageFilter.GaussianBlur(1.5))
    found = faces.detect(img)
    assert len(found) == 3
    for cx, cy, _ in centres:
        assert any(f.box[0] < cx < f.box[2] and f.box[1] < cy < f.box[3] for f in found)
    assert faces.detect(Image.new("RGB", (900, 600), (120, 150, 170))) == []  # an empty wall: nothing
