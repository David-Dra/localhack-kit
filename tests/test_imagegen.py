import json

import httpx
import pytest
from conftest import make_app

from kit import llm
from kit.apps import RunRequest, load_app
from kit.capabilities import run as run_capability

B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


@pytest.fixture
def app(cfg):
    make_app(cfg.root, "poster", entry="imagegen", ui="text", prompts={"system": "A poster of {{input}}, flat colors"})
    return load_app(cfg.root, "poster")


def test_image_b64_returned(cfg, app, lemonade):
    seen = lemonade(lambda req: httpx.Response(200, json={"created": 0, "data": [{"b64_json": B64}]}))
    r = run_capability(cfg, app, RunRequest(input="a red fox"))
    assert seen[0].url.path.endswith("/images/generations")
    body = json.loads(seen[0].content)
    assert body["model"] == "mac-image"
    assert body["prompt"] == "A poster of a red fox, flat colors"
    assert body["response_format"] == "b64_json"
    assert r.data == {"image_b64": B64}
    assert r.model == "mac-image"


def test_empty_input_400(cfg, app):
    with pytest.raises(ValueError, match="describe the image"):
        run_capability(cfg, app, RunRequest(input="  "))


def test_no_image_in_reply_is_readable_error(cfg, app, lemonade):
    lemonade(lambda req: httpx.Response(200, json={"created": 0, "data": []}))
    with pytest.raises(llm.LemonadeError, match="no image"):
        run_capability(cfg, app, RunRequest(input="a fox"))
