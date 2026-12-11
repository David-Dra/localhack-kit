"""Use local, labelled inbox evaluations to permit existing low-risk card actions."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from kit.homebase import handpicked_trust_enabled as enabled

HERE = Path(__file__).resolve().parent
MIN_EXAMPLES = 10


def classifier_revision() -> str:
    digest = hashlib.sha256()
    for path in ("prompts/_classify.md", "prompts/_classify.schema.json", "skills/intake.py", "skills/_trust.py"):
        digest.update((HERE / path).read_bytes())
    return digest.hexdigest()


def classifier_signature(cfg) -> str:
    from kit.llm import thinking_allowed

    scope = {
        "endpoint": cfg.lemonade_url,
        "revision": classifier_revision(),
        "thinking": thinking_allowed(cfg),
        "model_options": cfg.options_for(cfg.models.get("chat", "")),
    }
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def require_local_classifier(cfg) -> str:
    from kit.capabilities.handpicked import available_models

    model = cfg.models.get("chat")
    if model not in {entry["id"] for entry in available_models(cfg)}:
        raise ValueError("The classifier must be a downloaded direct local chat model.")
    return model


def status(cfg, sandbox: Path) -> dict:
    if not enabled():
        return {"enabled": False, "buckets": []}

    buckets = []
    model = cfg.models.get("chat") if cfg else None
    try:
        report = json.loads((sandbox / "handpicked_trust.json").read_text(encoding="utf-8"))
        if not model or report["model"] != model or report["classifier_signature"] != classifier_signature(cfg):
            return {"enabled": True, "buckets": []}
        for kind, counts in sorted(report["buckets"].items()):
            actual, predicted, correct = (counts[key] for key in ("actual", "predicted", "correct"))
            if not all(type(count) is int and count >= 0 for count in (actual, predicted, correct)):
                raise ValueError("invalid bucket counts")
            if correct > min(actual, predicted):
                raise ValueError("inconsistent bucket counts")
            total = max(actual, predicted)
            trusted = min(actual, predicted) >= MIN_EXAMPLES and correct * 10 >= total * 9
            buckets.append(
                {"type": kind, "correct": correct, "total": total, "status": "trusted" if trusted else "review"}
            )
    except (OSError, UnicodeError, AttributeError, KeyError, TypeError, ValueError):
        buckets = []
    return {"enabled": True, "buckets": buckets}


def permits(card: dict, cfg, sandbox: Path) -> bool:
    if not enabled():
        return True
    if (
        card.get("warning")
        or not cfg
        or card.get("classification_model") != cfg.models.get("chat")
        or card.get("classifier_signature") != classifier_signature(cfg)
    ):
        return False
    return any(
        row["type"] == card.get("type") and row["status"] == "trusted" for row in status(cfg, sandbox)["buckets"]
    )


def evaluate(cfg, labelled_items: Path, inbox_root: Path) -> dict:
    """Score the exact Homebase classifier on held-out, human-labelled items."""
    import importlib.util

    model = require_local_classifier(cfg)
    spec = importlib.util.spec_from_file_location("homebase_calibration_intake", HERE / "skills" / "intake.py")
    intake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(intake)
    intake.SANDBOX = inbox_root
    labels = json.loads(labelled_items.read_text(encoding="utf-8"))
    if not isinstance(labels, dict) or not labels:
        raise ValueError("Provide a JSON object mapping inbox item paths to their human-assigned types.")

    seen = set()
    for path, kind in labels.items():
        if kind not in intake.TYPES:
            raise ValueError(f"Unknown labelled type for {path}.")
        text, _ = intake._read_text(intake._resolve(path))
        if not text.strip() or text in seen:
            raise ValueError(f"Missing or duplicate classifier input for {path}.")
        seen.add(text)

    signature = classifier_signature(cfg)
    actual, predicted, correct = Counter(labels.values()), Counter(), Counter()
    for path, kind in labels.items():
        out = intake._classify_item(path, capture_evidence=True, cfg=cfg)
        if out.get("classification_model") != model or out.get("classifier_signature") != signature:
            raise ValueError(f"{path}: the configured model did not classify the item directly with the JSON schema.")
        if not out.get("warning"):
            guessed = out["type"]
            predicted[guessed] += 1
            if guessed == kind:
                correct[kind] += 1
    return {
        "model": model,
        "classifier_signature": signature,
        "buckets": {
            kind: {"actual": actual[kind], "predicted": predicted[kind], "correct": correct[kind]}
            for kind in sorted(actual.keys() | predicted.keys())
        },
    }


if __name__ == "__main__":
    import argparse

    from kit.config import load_config

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path, help="JSON object mapping relative inbox paths to human-assigned types")
    parser.add_argument("--inbox-root", type=Path, default=HERE / "sandbox")
    parser.add_argument("--profile", help="Use the same profile as the running kit")
    args = parser.parse_args()
    print(json.dumps(evaluate(load_config(profile=args.profile), args.labels, args.inbox_root), indent=2))
