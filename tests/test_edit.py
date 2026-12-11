"""kit/edit.py, /api/edit and the edit_image tool. Lemonade's /images/edits is faked."""

import base64
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from test_agent import tool_call_reply

from conftest import chat_completion, make_app
from kit import edit, llm, settings, toolbox
from kit.apps import RunRequest, load_app
from kit.config import load_config

EDIT_PROFILE = """
lemonade_url: http://localhost:13305/api/v1
models:
  chat: mac-chat
  embed: mac-embed
  image: mac-image
  edit: Flux-Test-GGUF
custom:
  Flux-Test-GGUF:
    recipe: sd-cpp
    checkpoints: {main: org/flux:flux.gguf, text_encoder: org/llm:llm.gguf, vae: org/vae:vae.safetensors}
    options: {steps: 4, cfg_scale: 1}
"""


@pytest.fixture
def ecfg(root):
    (root / "profiles" / "mac.yaml").write_text(EDIT_PROFILE)
    return load_config(root=root)


def jpeg(w=64, h=48) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), "skyblue").save(out, "JPEG")
    return out.getvalue()


def edited_png(size=(64, 48)) -> str:
    """What Lemonade sends back: a PNG with the prompt written into a text chunk."""
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "make the sky purple, Steps: 4")
    out = io.BytesIO()
    Image.new("RGB", size, "purple").save(out, "PNG", pnginfo=info)
    return base64.b64encode(out.getvalue()).decode()


def form(req: httpx.Request) -> tuple[dict, bytes]:
    """The text fields and the uploaded picture of a multipart request."""
    body = req.read()
    boundary = req.headers["content-type"].split("boundary=")[1].encode()
    fields, picture = {}, b""
    for part in body.split(b"--" + boundary)[1:-1]:
        head, _, value = part.partition(b"\r\n\r\n")
        value = value[:-2]
        name = head.split(b'name="')[1].split(b'"')[0].decode()
        if b"filename=" in head:
            picture = value
        else:
            fields[name] = value.decode()
    return fields, picture


def fake_lemonade(lemonade, chat=None, downloaded=("Flux-Test-GGUF",), status=200):
    """Lemonade with /images/edits, /unload, /models, and chat replies from `chat` (a list) for the agent."""
    queue = list(chat or [])

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/images/edits"):
            if status != 200:
                return httpx.Response(status, json={"error": {"message": "model not found"}})
            return httpx.Response(200, json={"created": 0, "data": [{"b64_json": edited_png()}]})
        if path.endswith("/unload"):
            return httpx.Response(200, json={"status": "success"})
        if path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in downloaded]})
        return httpx.Response(200, json=queue.pop(0) if len(queue) > 1 else queue[0])

    loaded = {"all_models_loaded": [
        {"model_name": "mac-chat", "type": "llm"},
        {"model_name": "mac-embed", "type": "embedding"},
    ]}  # fmt: skip
    return lemonade(handler, info={"health": loaded})


def test_fit_keeps_the_shape_and_caps_the_area():
    assert edit.fit(64, 48) == (64, 48)
    w, h = edit.fit(1600, 1200)
    assert w * h <= edit.MAX_PIXELS and w % 16 == 0 and h % 16 == 0
    assert abs(w / h - 4 / 3) < 0.05
    assert edit.fit(4000, 10) == (4000, 16)  # never below one 16-pixel block


def test_edit_sends_the_picture_size_and_model_options_and_frees_the_chat_model(ecfg, lemonade):
    seen = fake_lemonade(lemonade)
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg(1600, 1200)).decode()
    b64, ms, name = edit.edit_b64(ecfg, url, "  make the   sky purple ")
    assert name == "Flux-Test-GGUF" and ms >= 0
    paths = [r.url.path.rsplit("/", 1)[-1] for r in seen if r.method == "POST"]
    unloads = [json.loads(r.content) for r in seen if r.url.path.endswith("/unload")]
    # before: the LLM goes (the small embedding model stays); after: the edit model frees its 5.5 GB again
    assert unloads == [{"model_name": "mac-chat"}, {"model_name": "Flux-Test-GGUF"}]
    assert paths.index("edits") < len(paths) - 1 and paths[-1] == "unload"
    call = next(r for r in seen if r.url.path.endswith("/images/edits"))
    fields, picture = form(call)
    w, h = edit.fit(1600, 1200)
    assert fields == {
        "model": "Flux-Test-GGUF",
        "prompt": "make the sky purple",
        "size": f"{w}x{h}",
        "response_format": "b64_json",
        "steps": "4",
        "cfg_scale": "1",
    }
    assert Image.open(io.BytesIO(picture)).size == (w, h)
    out = Image.open(io.BytesIO(base64.b64decode(b64)))
    assert out.getpixel((1, 1)) == (128, 0, 128)
    assert "parameters" not in out.info  # the prompt Lemonade wrote into the PNG is gone


def test_edit_refuses_an_empty_instruction_and_explains_a_missing_model(ecfg, lemonade):
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg()).decode()
    with pytest.raises(ValueError, match="say what to change"):
        edit.edit_b64(ecfg, url, "   ")
    seen = fake_lemonade(lemonade, status=404)
    with pytest.raises(llm.LemonadeError, match="setup script"):
        edit.edit_b64(ecfg, url, "add a hat")
    assert json.loads(seen[-1].content) == {"model_name": "Flux-Test-GGUF"}  # freed after a failed edit too


def test_available_says_why_not(cfg, ecfg, lemonade):
    ok, why = edit.available(cfg)  # the plain test profile has no edit model
    assert not ok and "no edit model set" in why
    fake_lemonade(lemonade, downloaded=("mac-chat",))
    ok, why = edit.available(ecfg)
    assert not ok and "not downloaded" in why
    fake_lemonade(lemonade)
    assert edit.available(ecfg) == (True, "")


def test_api(ecfg, lemonade):
    from kit.server import create_app

    fake_lemonade(lemonade)
    client = TestClient(create_app(ecfg))
    assert client.get("/api/edit").json() == {"available": True, "model": "Flux-Test-GGUF"}
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg()).decode()
    r = client.post("/api/edit", json={"image": url, "prompt": "make the sky purple"})
    assert r.status_code == 200 and r.json()["model"] == "Flux-Test-GGUF"
    assert client.post("/api/edit", json={"image": "data:image/png;base64,!!", "prompt": "x"}).status_code == 400
    assert client.post("/api/edit", json={"image": url, "prompt": ""}).status_code == 400


def test_tool_edits_the_attached_photo(ecfg, lemonade):
    make_app(ecfg.root, "alpha")
    fake_lemonade(
        lemonade,
        chat=[tool_call_reply("edit_image", {"instruction": "make the sky purple"}), chat_completion("Done.")],
    )
    photo = "data:image/jpeg;base64," + base64.b64encode(jpeg()).decode()
    req = RunRequest(input="make the sky purple", image=photo, tools=True)
    r = toolbox.run(ecfg, load_app(ecfg.root, "alpha"), req)
    assert r.text == "Done."
    assert r.data["steps"][0]["result"].startswith("picture edited with Flux-Test-GGUF")
    assert len(r.data["images"]) == 1


def test_no_edit_tool_without_an_edit_model(cfg, ecfg, lemonade):
    ctx = toolbox.Context(cfg, load_app(cfg.root, make_app(cfg.root, "beta").name), RunRequest())
    assert "edit_image" not in {t.__name__ for t in toolbox.model_tools(ctx)}
    assert "models: edit" in toolbox._describe(cfg, "edit_image")["needs"]
    fake_lemonade(lemonade)
    assert toolbox._describe(ecfg, "edit_image")["needs"] is None


def test_settings_offer_the_custom_model_for_editing(ecfg, lemonade):
    def handler(req):
        return httpx.Response(200, json={"data": [
            {"id": "Flux-Test-GGUF", "labels": ["custom", "image"]},
            {"id": "mac-image", "labels": ["image"]},
            {"id": "Lemonade-Edit", "labels": ["image", "edit"]},
        ]})  # fmt: skip

    lemonade(handler)
    choices, err = settings._choices(ecfg)
    assert err is None
    assert choices["edit"] == ["Flux-Test-GGUF", "Lemonade-Edit"]  # not the plain image model
    assert "Flux-Test-GGUF" in choices["image"]
