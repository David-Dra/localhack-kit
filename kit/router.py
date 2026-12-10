"""Lemonade's router (collection.router): one model name, user.Kit-Router, that picks a model for every prompt.

The profile's `router:` block lists the routes (Lemonade's own match syntax) by role or model name. This module turns
it into Lemonade's policy JSON with real model names, registers it (POST /models/register writes the definition and
downloads nothing) and asks Lemonade why it would pick a model for a prompt (POST /routing/validate). Answers routed
through it carry `route` (see kit/llm.routed). Pick user.Kit-Router as the chat model on the settings page to use it.

    python -m kit.router [--profile P] [--check]
"""

from __future__ import annotations

import argparse
import json
import sys

from kit import llm
from kit.config import ROLES, Config, _read_yaml, default_models, load_config

NAME = "user.Kit-Router"
TOPIC = "topic"  # the classifier id the profile's `topics:` become; routes refer to it as {classifier: topic}


def spec(cfg: Config) -> dict:
    """The active profile's `router:` block ({} when it has none)."""
    block = _read_yaml(cfg.root / "profiles" / f"{cfg.profile}.yaml").get("router")
    return block if isinstance(block, dict) else {}


def _have(name: str, downloaded: set[str]) -> bool:
    # Lemonade lists a custom "user.X" model as "X" (MedGemma) but a collection as "user.X": accept either.
    return name in downloaded or name.removeprefix("user.") in downloaded or f"user.{name}" in downloaded


def policy(cfg: Config, downloaded: set[str] | None = None) -> dict:
    """{"policy": Lemonade's router JSON, "skipped": optional routes left out, [{id, model}]}.

    Roles resolve through the profile (not the settings page, where the chat model may be the router itself). Raises
    ValueError when the profile has no router or a required model is not downloaded."""
    s = spec(cfg)
    if not s or not s.get("routes"):
        raise ValueError(f"profiles/{cfg.profile}.yaml has no `router:` block with routes")
    have = downloaded if downloaded is not None else set(llm.downloaded_models(cfg))
    base = default_models(cfg.root, cfg.profile)

    def model(x: str) -> str:
        return base.get(x) or x if x in ROLES else x

    def need(name: str, what: str) -> str:
        if not _have(name, have):
            raise ValueError(
                f"{what}: {name} is not downloaded. Pull it first (lemonade pull {name}): "
                "the kit never lets Lemonade download a model while it runs."
            )
        return name

    default = need(model(str(s.get("default") or "chat")), "default model")
    rules, skipped = [], []
    for r in s["routes"]:
        to = model(str(r["to"]))
        if not _have(to, have):
            if r.get("optional"):
                skipped.append({"id": r["id"], "model": to})
                continue
            need(to, f"route {r['id']}")
        rules.append({"id": str(r["id"]), "match": r["match"], "route_to": to})
    candidates = list(dict.fromkeys([default] + [r["route_to"] for r in rules]))
    routing: dict = {"candidates": candidates, "default_model": default, "rules": rules}
    components = list(candidates)
    if s.get("topics"):
        embed = need(model("embed"), "topics (the embed model scores them)")
        topics = {str(k): [str(p) for p in v] for k, v in s["topics"].items()}
        routing["classifiers"] = [
            {"id": TOPIC, "type": "semantic_similarity", "model": embed, "reference_phrases": topics}
        ]
        components.append(embed)
    return {
        "policy": {
            "version": "1",
            "model_name": NAME,
            "recipe": "collection.router",
            "components": list(dict.fromkeys(components)),
            "routing": routing,
        },
        "skipped": skipped,
    }


def _fingerprint(routing: dict) -> str:
    """Everything that changes a decision (rules with their thresholds, topics, models), in a stable form."""
    keys = ("default_model", "candidates", "rules", "classifiers")
    return json.dumps({k: routing.get(k) or None for k in keys}, sort_keys=True)


def status(cfg: Config) -> dict:
    """What the settings page shows: the profile's routes, whether Lemonade has the router and whether it is current."""
    out: dict = {"name": NAME, "profile": cfg.profile, "configured": bool(spec(cfg)), "registered": False}
    out["current"] = False
    out["in_use"] = cfg.models.get("chat") == NAME
    if not out["configured"]:
        return out
    try:
        built = policy(cfg)
    except (ValueError, llm.LemonadeError) as e:
        return {**out, "error": str(e)}
    out.update(policy=built["policy"], skipped=built["skipped"])
    registered = llm.lemonade_get(cfg, f"models/{NAME}")
    if registered.get("id"):
        out["registered"] = True
        out["current"] = _fingerprint(registered.get("routing") or {}) == _fingerprint(built["policy"]["routing"])
    return out


def register(cfg: Config) -> dict:
    """Register (or update) user.Kit-Router in Lemonade from the profile. Downloads nothing."""
    built = policy(cfg)
    llm.lemonade_post(cfg, "models/register", built["policy"])
    return status(cfg)


def explain(cfg: Config, prompt: str) -> dict:
    """Lemonade's decision for a prompt without answering it: {model, rule, trace: [{condition, result, score?}]}."""
    if not prompt.strip():
        raise ValueError("type a prompt to test")
    built = policy(cfg)
    body = {"policy": built["policy"], "prompt": prompt, "route_trace": True}
    decision = llm.lemonade_post(cfg, "routing/validate", body).get("decision") or {}
    rule = decision.get("matched_rule") or "default"
    return {"model": decision.get("route_to"), "rule": rule, "trace": decision.get("trace") or []}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kit.router", description=__doc__.split("\n\n")[0])
    ap.add_argument("--profile")
    ap.add_argument("--check", action="store_true", help="show the routes and Lemonade's state; change nothing")
    args = ap.parse_args(argv)
    cfg = load_config(profile=args.profile)
    try:
        st = status(cfg) if args.check else register(cfg)
    except (ValueError, llm.LemonadeError) as e:
        print(f"FAIL router: {e}")
        return 1
    if not st["configured"]:
        print(f"INFO router: profiles/{cfg.profile}.yaml has no router: block")
        return 0
    if st.get("error"):
        print(f"FAIL router: {st['error']}")
        return 1
    routing = st["policy"]["routing"]
    for r in routing["rules"]:
        print(f"  {r['id']:<22} -> {r['route_to']}")
    print(f"  {'(anything else)':<22} -> {routing['default_model']}")
    for s in st["skipped"]:
        print(f"  {s['id']:<22} left out: {s['model']} is not downloaded")
    state = (
        "registered, up to date"
        if st["current"]
        else "registered, out of date"
        if st["registered"]
        else "not registered"
    )
    print(f"{'PASS' if st['current'] else 'INFO'} router {NAME}: {state}")
    if not st["current"]:
        print("  run: python -m kit.router   (registers it; downloads nothing)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
