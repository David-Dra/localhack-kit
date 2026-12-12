"""Lemonade's router (kit/router.py): policy from the profile, registration, routed answers, the settings page API."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import chat_completion, make_app
from kit import llm, router, smoke
from kit.capabilities import agent
from kit.config import load_config
from kit.server import create_app

ROUTER_YAML = """
router:
  default: chat
  topics:
    medical: [my friend is bleeding, a burn on my hand]
  routes:
    - id: photos-to-vision
      match: {has_images: true}
      to: vision
    - id: medical
      match: {classifier: topic, label: medical, min_score: 0.45}
      to: med-model
      optional: true
    - id: hard
      match: {keywords_any: [prove]}
      to: big-chat
"""


class FakeLemonade:
    """Downloaded models, a model registry and a router that answers by a fixed decision."""

    def __init__(self, downloaded=("mac-chat", "mac-vision", "mac-embed", "big-chat")):
        self.downloaded = list(downloaded)
        self.registered: dict | None = None
        self.decision = {"route_to": "big-chat", "matched_rule": "hard", "default_used": False}
        self.posts: list[tuple[str, dict]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "GET" and path.endswith("/models"):
            ids = self.downloaded + ([router.NAME] if self.registered else [])
            data = [{"id": i, "object": "model", "created": 0, "owned_by": "x", "labels": ["chat"]} for i in ids]
            return httpx.Response(200, json={"object": "list", "data": data})
        if req.method == "GET" and path.endswith(f"/models/{router.NAME}"):
            if not self.registered:
                return httpx.Response(404, json={"error": {"message": "not found"}})
            return httpx.Response(200, json={"id": router.NAME, "routing": self.registered["routing"]})
        body = json.loads(req.content or b"{}")
        self.posts.append((path.rsplit("/", 2)[-2] + "/" + path.rsplit("/", 1)[-1], body))
        if path.endswith("/models/register"):
            self.registered = body
            return httpx.Response(200, json={"canonical_model_name": router.NAME})
        if path.endswith("/routing/validate"):
            trace = [{"condition": "classifier:topic", "label": "medical", "result": False, "score": 0.31}]
            return httpx.Response(200, json={"decision": {**self.decision, "trace": trace}})
        if path.endswith("/chat/completions"):
            reply = chat_completion("ok", model=body["model"])
            if body["model"] == router.NAME:
                reply["model"] = self.decision["route_to"]
                reply["x_lemonade_route"] = self.decision
            return httpx.Response(200, json=reply)
        return httpx.Response(404)


@pytest.fixture
def fake(root, lemonade):
    with open(root / "profiles" / "mac.yaml", "a") as f:
        f.write(ROUTER_YAML)
    lem = FakeLemonade()
    lemonade(lem)
    return lem


def test_policy_resolves_roles_and_leaves_out_optional_routes_that_are_not_downloaded(root, fake):
    built = router.policy(load_config(root=root))
    p, routing = built["policy"], built["policy"]["routing"]
    assert p["model_name"] == router.NAME and p["recipe"] == "collection.router"
    assert [(r["id"], r["route_to"]) for r in routing["rules"]] == [
        ("photos-to-vision", "mac-vision"),
        ("hard", "big-chat"),
    ]
    assert built["skipped"] == [{"id": "medical", "model": "med-model"}]
    assert routing["default_model"] == "mac-chat" and routing["candidates"] == ["mac-chat", "mac-vision", "big-chat"]
    assert routing["classifiers"][0]["model"] == "mac-embed"  # topics are scored by the embed model
    assert p["components"] == ["mac-chat", "mac-vision", "big-chat", "mac-embed"]


def test_optional_route_comes_back_once_its_model_is_downloaded_even_as_user_model(root, fake):
    fake.downloaded.append("med-model")  # Lemonade lists custom user.X models as X
    rules = router.policy(load_config(root=root))["policy"]["routing"]["rules"]
    assert ("medical", "med-model") in [(r["id"], r["route_to"]) for r in rules]


def test_a_required_model_that_is_not_downloaded_is_refused_with_the_pull_command(root, fake):
    fake.downloaded.remove("big-chat")
    with pytest.raises(ValueError, match="big-chat is not downloaded.*lemonade pull big-chat"):
        router.policy(load_config(root=root))


def test_a_profile_without_router_block(cfg, lemonade):
    lemonade(FakeLemonade())
    assert router.status(cfg) == {
        "name": router.NAME, "profile": "mac", "configured": False, "registered": False, "current": False,
        "in_use": False,
    }  # fmt: skip
    with pytest.raises(ValueError, match="no `router:` block"):
        router.policy(cfg)


def test_register_downloads_nothing_and_status_follows_the_profile(root, fake):
    cfg = load_config(root=root)
    assert router.status(cfg)["registered"] is False
    st = router.register(cfg)
    assert [p for p, _ in fake.posts] == ["models/register"]  # no /pull: nothing can download
    assert st["registered"] and st["current"]
    # Only a route's condition changes in the profile: Lemonade's copy is out of date until registered again.
    profile = root / "profiles" / "mac.yaml"
    profile.write_text(profile.read_text().replace("keywords_any: [prove]", "keywords_any: [prove, why]"))
    assert router.status(cfg)["current"] is False
    assert router.register(cfg)["current"] is True


def test_a_routed_answer_names_the_rule_and_the_model_that_answered(root, fake):
    cfg = load_config(root=root)
    r = llm.chat(cfg, [{"role": "user", "content": "prove it"}], model=router.NAME)
    assert r.model == "big-chat" and r.route == {"router": router.NAME, "rule": "hard", "model": "big-chat"}
    fake.decision = {"route_to": "mac-chat", "matched_rule": "", "default_used": True}
    assert llm.chat(cfg, [{"role": "user", "content": "hi"}], model=router.NAME).route["rule"] == "default"
    plain = llm.chat(cfg, [{"role": "user", "content": "hi"}])
    assert plain.model == "mac-chat" and plain.route is None


def test_the_agent_loop_reports_the_routed_model(root, fake):
    cfg = load_config(root=root)

    def noop() -> str:
        """Do nothing."""
        return ""

    r = agent.run_openai(cfg, "sys", [noop], "prove it", model=router.NAME)
    assert r.model == "big-chat" and r.route["rule"] == "hard"


def test_explain_shows_the_decision_and_topic_scores(root, fake):
    d = router.explain(load_config(root=root), "prove that 17 is prime")
    assert d["model"] == "big-chat" and d["rule"] == "hard" and d["trace"][0]["score"] == 0.31
    path, body = fake.posts[-1]
    assert path == "routing/validate" and body["prompt"] == "prove that 17 is prime" and body["route_trace"] is True
    with pytest.raises(ValueError, match="type a prompt"):
        router.explain(load_config(root=root), "  ")


def test_settings_page_registers_tests_and_uses_the_router(root, fake):
    make_app(root, "notes")
    client = TestClient(create_app(load_config(root=root)))
    assert client.get("/api/router").json()["registered"] is False
    assert client.post("/api/router/register").json()["current"] is True
    explained = client.post("/api/router/explain", json={"prompt": "prove it"}).json()
    assert explained["model"] == "big-chat"
    # Once registered, the router is a downloaded chat model: the settings page can make it the chat model.
    assert client.put("/api/settings", json={"models": {"chat": router.NAME}}).status_code == 200
    assert client.get("/api/router").json()["in_use"] is True
    run = client.post("/api/apps/notes/run", json={"input": "prove it"}).json()
    assert run["model"] == "big-chat" and run["route"]["rule"] == "hard"
    assert client.post("/api/router/explain", json={"prompt": ""}).status_code == 400


def test_lemonade_refusing_a_policy_is_a_readable_error(root, fake, lemonade):
    def refuse(req):
        if req.url.path.endswith("/models/register"):
            return httpx.Response(400, json={"error": {"message": "unknown condition 'topik'"}})
        return fake(req)

    lemonade(refuse)
    with pytest.raises(llm.LemonadeError, match="refused models/register.*unknown condition 'topik'"):
        router.register(load_config(root=root))


def test_smoke_checks_a_routed_call_only_once_registered(root, fake, capsys, monkeypatch):
    monkeypatch.setenv("LOCALHACK_OFFLINE", "0")
    monkeypatch.setattr(smoke, "load_config", lambda profile=None: load_config(root=root))
    fake.downloaded += ["mac-stt", "mac-tts", "mac-image"]
    smoke.main([])
    assert "INFO router  not registered; register it with: python -m kit.router" in capsys.readouterr().out
    router.register(load_config(root=root))
    smoke.main([])
    assert f"PASS router call  ({router.NAME}: rule hard -> big-chat" in capsys.readouterr().out


def _vec(text: str) -> list[float]:
    t = text.lower()
    return [1.0, 0.0] if ("bleed" in t or "burn" in t) else [0.0, 1.0] if "mail" in t else [0.6, -0.8]


def test_keywords_underline_the_words_that_pulled_the_route(root, fake, monkeypatch):
    monkeypatch.setattr(router, "_vectors", {})
    monkeypatch.setattr(llm, "embed", lambda cfg, texts, *a, **k: [_vec(t) for t in texts])
    cfg = load_config(root=root)
    groups = {"email": "Email: search and read the mailbox"}

    got = router.keywords(cfg, "Please prove my friend's bleeding mail is fine", groups, rule="medical")
    words = {w["word"]: (w["label"], w["kind"], w["score"]) for w in got["words"]}
    assert words["bleeding"] == ("medical", "topic", 1.0)  # the winning rule's topic, scored by the embed model
    assert words["mail"] == ("email", "group", 1.0)  # a picked group's description
    assert "prove" not in words  # a keyword of another rule does not count
    assert "please" not in words and "fine" not in words  # stop words and weak matches stay plain

    every = router.keywords(cfg, "Please prove it", {}, rule=None)
    assert every["words"] == [{"word": "prove", "label": "hard", "kind": "rule", "score": 1.0}]
    assert router.keywords(cfg, "my friend is bleeding", {}, rule="default")["words"] == []  # default: no topic
