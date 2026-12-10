"""kit/cutout.py, /api/cutout and the cut_out tool. The IS-Net model is faked: it 'finds' the bright pixels."""

import base64
import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_agent import scripted, tool_call_reply

from conftest import chat_completion, make_app
from kit import cutout, toolbox
from kit.apps import RunRequest, load_app


class FakeIsNet:
    def __init__(self):
        self.shapes = []

    def get_inputs(self):
        return [type("I", (), {"name": "input_image"})()]

    def run(self, _outputs, feeds):
        x = feeds["input_image"]
        self.shapes.append(x.shape)
        assert x.dtype == np.float32 and -0.5 <= x.min() and x.max() <= 0.5  # rembg's scaling for IS-Net
        return [x.mean(axis=1, keepdims=True) * 7 + 3]  # any range: the mask is min-max scaled


@pytest.fixture
def isnet(monkeypatch, tmp_path):
    model = tmp_path / "isnet.onnx"
    model.write_bytes(b"fake")
    fake = FakeIsNet()
    monkeypatch.setattr(cutout, "MODEL", model)
    monkeypatch.setattr(cutout, "_session", lambda path: fake)
    return fake


def picture(w=64, h=48) -> bytes:
    """A white square on black: the fake model keeps the square."""
    img = Image.new("RGB", (w, h), "black")
    img.paste((255, 255, 255), (16, 12, 48, 36))
    out = io.BytesIO()
    img.save(out, "JPEG")
    return out.getvalue()


def alpha(png: bytes) -> np.ndarray:
    img = Image.open(io.BytesIO(png))
    assert img.mode == "RGBA"
    return np.asarray(img)[:, :, 3]


def test_cut_out_makes_the_background_transparent(isnet):
    png, ms = cutout.cut_out(picture())
    a = alpha(png)
    assert a.shape == (48, 64) and ms >= 0
    assert a[24, 32] > 200 and a[2, 2] < 30  # the square stays, the black background goes
    assert isnet.shapes == [(1, 3, 1024, 1024)]


def test_refuses_what_it_cannot_read(isnet):
    with pytest.raises(ValueError, match="not an image"):
        cutout.cut_out(b"not a picture")
    with pytest.raises(ValueError, match="data:image"):
        cutout.from_data_url("https://example.com/a.png")


def test_missing_model_says_how_to_fetch_it(monkeypatch, tmp_path):
    monkeypatch.setattr(cutout, "MODEL", tmp_path / "none.onnx")
    assert not cutout.available()
    with pytest.raises(ValueError, match="fetch_vendor.py cutout"):
        cutout.cut_out(picture())


def test_api(cfg, isnet, monkeypatch, tmp_path):
    from kit.server import create_app

    client = TestClient(create_app(cfg))
    assert client.get("/api/cutout").json() == {"available": True}
    url = "data:image/jpeg;base64," + base64.b64encode(picture()).decode()
    r = client.post("/api/cutout", json={"image": url})
    assert r.status_code == 200
    assert alpha(base64.b64decode(r.json()["image_b64"]))[24, 32] > 200
    assert client.post("/api/cutout", json={"image": "data:image/png;base64,!!"}).status_code == 400
    monkeypatch.setattr(cutout, "MODEL", tmp_path / "gone.onnx")
    assert client.get("/api/cutout").json()["available"] is False
    assert "fetch_vendor.py cutout" in client.post("/api/cutout", json={"image": url}).json()["error"]


def test_tool_cuts_out_the_attached_photo(cfg, isnet, lemonade):
    make_app(cfg.root, "alpha")
    lemonade(scripted(tool_call_reply("cut_out", {"image": "photo"}), chat_completion("Here is your sticker.")))
    photo = "data:image/jpeg;base64," + base64.b64encode(picture()).decode()
    r = toolbox.run(cfg, load_app(cfg.root, "alpha"), RunRequest(input="cut this out", image=photo, tools=True))
    assert r.text == "Here is your sticker."
    assert r.data["steps"][0]["result"].startswith("background removed in")
    assert alpha(base64.b64decode(r.data["images"][0]))[24, 32] > 200
    assert r.data["cutouts"] == [0]


def test_tool_without_a_picture_explains(cfg, isnet):
    ctx = toolbox.Context(cfg, load_app(cfg.root, make_app(cfg.root, "beta").name), RunRequest())
    tool = next(t for t in toolbox.model_tools(ctx) if t.__name__ == "cut_out")
    with pytest.raises(ValueError, match="no photo"):
        tool("last")
    ctx.images.append(base64.b64encode(picture()).decode())  # a picture make_image drew
    assert "image 2 is the cut-out" in tool("photo")  # no photo attached: the last picture is used
