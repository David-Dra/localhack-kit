"""Compare downloaded local models against a person's labelled decisions."""

import argparse
import asyncio
import hashlib
import ipaddress
import json
import math
import statistics
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from kit import llm
from kit.config import Config, load_config

ACTIONS = ("finish", "learn", "reference", "archive", "quarantine_candidate")
LOCAL_CHAT_RECIPES = {"llamacpp", "llamacpp-hrx", "flm", "ryzenai-llm", "ds4", "vllm"}
TOLERANCE = 0.05
RAM_SHARE = 0.7  # the AMD GAIA Hardware Advisor rule: a model may use at most 70% of the RAM
MAX_CANDIDATES = 3


class Decision(NamedTuple):
    item: str
    expected: dict
    groups: list[str]


def _read_decisions(filename: str, data: bytes) -> list[Decision]:
    try:
        contents = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{filename} must be UTF-8 encoded.") from None
    decisions = []
    seen_items = set()
    for line, content in enumerate(contents.splitlines(), 1):
        if not content.strip():
            continue
        try:
            messages = json.loads(content)["messages"]
            user, answer = messages[-2:]
            if user["role"] != "user" or answer["role"] != "assistant":
                raise ValueError
            item = user["content"]
            group_lines = [
                line.partition(":")[2].split("|") for line in item.splitlines() if line.startswith("Allowed groups:")
            ]
            if len(group_lines) != 1:
                raise ValueError
            groups = list(dict.fromkeys(group.strip() for group in group_lines[0] if group.strip()))
            expected = json.loads(answer["content"])
            item_key = _item_key(item)
            if _validation_error(expected, groups) or item_key in seen_items:
                raise ValueError
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise ValueError(f"{filename} has an invalid or duplicate decision on line {line}.") from None
        seen_items.add(item_key)
        decisions.append(Decision(item, expected, groups))
    if not decisions:
        raise ValueError(f"{filename} has no labelled decisions.")
    return decisions


def _item_key(item: str) -> str:
    return " ".join(line.strip() for line in item.casefold().splitlines() if not line.startswith("allowed groups:"))


def _schema(groups: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "group": {"type": "string", "enum": groups},
        },
        "required": ["action", "group"],
        "additionalProperties": False,
    }


def _validation_error(answer: object, groups: list[str]) -> str:
    if not isinstance(answer, dict) or answer.keys() != {"action", "group"}:
        return "expected an object with action and group keys"
    if answer["action"] not in ACTIONS:
        return "action is outside the action list"
    if answer["group"] not in groups:
        return "group is outside Allowed groups"
    return ""


def _answer(text: str) -> dict:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _check_reply(call: llm.Result, model: str) -> None:
    if call.route or call.reported_model != model or call.backend == "cloud":
        raise ValueError(f"Lemonade did not confirm {model} answered directly. Choose a direct local model.")


def _score(
    cfg: Config, model: str, decisions: list[Decision], prompt: str, *, fewshot: list, retry: str | None
) -> dict:
    calls = []
    action = group = 0
    exact_matches = []
    invalid = 0
    elapsed = 0.0
    for item, expected, groups in decisions:
        messages = [{"role": "system", "content": prompt}, *fewshot, {"role": "user", "content": item}]
        options = {
            "model": model,
            "temperature": 0,
            "max_tokens": 128,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        }
        started = time.perf_counter()
        if retry is None:
            result = llm.chat(cfg, messages, **options)
            _check_reply(result, model)
            calls.append(result)
            answer = _answer(result.text)
        else:
            schema = _schema(groups)
            result = llm.chat_json(cfg, messages, schema, **options)
            _check_reply(result, model)
            calls.append(result)
            answer = _answer(result.text)
            error = _validation_error(answer, groups)
            if error:
                messages.extend(
                    [
                        {"role": "assistant", "content": result.text},
                        {"role": "user", "content": retry.replace("{{error}}", error)},
                    ]
                )
                result = llm.chat_json(cfg, messages, schema, **options)
                _check_reply(result, model)
                calls.append(result)
                answer = _answer(result.text)
        if _validation_error(answer, groups):
            invalid += 1
            if retry is not None:
                answer = {}
        elapsed += time.perf_counter() - started
        action_correct = answer.get("action") == expected["action"]
        group_correct = answer.get("group") == expected["group"]
        action += action_correct
        group += group_correct
        exact_matches.append(action_correct and group_correct)
    speeds = [call.tokens_per_s for call in calls if call.tokens_per_s is not None]
    devices = {call.device for call in calls}
    schema_status = {call.schema for call in calls}
    return {
        "action": action / len(decisions),
        "group": group / len(decisions),
        "both": sum(exact_matches) / len(decisions),
        "exact_matches": exact_matches,
        "seconds_per_item": elapsed / len(decisions),
        "tokens_per_s": statistics.median(speeds) if speeds else None,
        "device": next(iter(devices)) if len(devices) == 1 else None,
        "schema": next(iter(schema_status)) if len(schema_status) == 1 else "mixed",
        "invalid": invalid,
        "retries": len(calls) - len(decisions),
    }


def verdict(models: list[dict], cloud: dict | None) -> dict:
    """Pick a qualifying minimum-size model when the comparison is measurable."""
    verdict = {"kind": "unknown", "model": None, "gap": None, "ram_saved_gb": None}
    if not models:
        return verdict
    best = max(row["harness"]["both"] for row in models)
    if cloud and best + TOLERANCE + 1e-12 < cloud["both"]:
        return {**verdict, "kind": "cloud", "gap": cloud["both"] - best}
    threshold = max(best, cloud["both"] if cloud else best) - TOLERANCE
    eligible = [row for row in models if row["harness"]["both"] + 1e-12 >= threshold]
    if len(eligible) > 1 and any(row["ram_gb"] is None for row in eligible):
        return verdict
    winner = min(eligible, key=lambda row: (row["ram_gb"] or 0, -row["harness"]["both"], row["model"]))
    saved = None
    if all(row["ram_gb"] is not None for row in models):
        saved = max(row["ram_gb"] for row in models) - winner["ram_gb"]
    return {**verdict, "kind": "local", "model": winner["model"], "ram_saved_gb": saved}


def _size_gb(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def _check_endpoint(url: str) -> None:
    endpoint = urlsplit(url)
    if endpoint.scheme in ("http", "https") and endpoint.hostname:
        if endpoint.hostname in ("localhost", "host.docker.internal"):
            return
        try:
            if ipaddress.ip_address(endpoint.hostname).is_loopback:
                return
        except ValueError:
            pass
    raise ValueError("Hand Picked needs Lemonade on this machine.")


def available_models(cfg: Config) -> list[dict]:
    """List downloaded, direct local chat models and their Lemonade catalog sizes in GB."""
    _check_endpoint(cfg.lemonade_url)
    with llm.direct_transport():
        catalog = llm.lemonade_get(cfg, "models").get("data")
    if not isinstance(catalog, list):
        raise llm.LemonadeError("Could not read the Lemonade model list. Start Lemonade and try again.")
    models = []
    for entry in catalog:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("id"), str)
            or entry.get("downloaded") is not True
            or entry.get("recipe") not in LOCAL_CHAT_RECIPES
            or entry.get("cloud_provider")
            or not isinstance(entry.get("labels"), list)
            or "chat" not in entry["labels"]
            or any(
                checkpoint.get("required") and checkpoint.get("present") is not True
                for checkpoint in entry.get("checkpoint_status") or []
                if isinstance(checkpoint, dict)
            )
        ):
            continue
        models.append({"id": entry["id"], "size_gb": _size_gb(entry.get("size"))})
    return sorted(models, key=lambda model: (model["size_gb"] is None, model["size_gb"] or 0, model["id"]))


def ram_gb(memory: object) -> float | None:
    """Read Lemonade's "Physical Memory" text, such as "31.6 GB", as a number of GB."""
    if not isinstance(memory, str):
        return None
    parts = memory.replace(",", ".").split()
    try:
        value = float(parts[0])
    except (IndexError, ValueError):
        return None
    unit = parts[1].upper() if len(parts) > 1 else "GB"
    return value / 1024 if unit.startswith("MB") else value * 1024 if unit.startswith("TB") else value


def candidates(models: list[dict], ram: float | None, limit: int = MAX_CANDIDATES) -> list[str]:
    """Pick the models to test, so the person never has to choose one.

    Keep the downloaded models that fit in 70% of the RAM, then take up to `limit` of them spread from the
    smallest to the largest. The verdict then picks the smallest one that is good enough."""
    fit = [
        model
        for model in models
        if model.get("size_gb") is not None and (ram is None or model["size_gb"] <= RAM_SHARE * ram)
    ]
    fit.sort(key=lambda model: (model["size_gb"], model["id"]))
    if len(fit) > limit > 1:
        fit = [fit[round(index * (len(fit) - 1) / (limit - 1))] for index in range(limit)]
    return list(dict.fromkeys(model["id"] for model in fit))[:limit]


def auto_candidates(cfg: Config) -> list[str]:
    """The models Hand Picked tests on this computer, chosen from what is downloaded and the RAM."""
    picked = candidates(available_models(cfg), ram_gb(llm.hardware(cfg).get("memory")))
    if not picked:
        raise ValueError("No downloaded local chat model fits this computer. Run the setup script to get one.")
    return picked


async def run(
    models: list[str],
    test_path: Path | None = None,
    *,
    cfg: Config | None = None,
    on_row: Callable[[dict], Awaitable[None]] | None = None,
    dataset: str | None = None,
) -> dict:
    """Score each model in order and await on_row after each complete model."""
    if not models or len(set(models)) != len(models):
        raise ValueError("Choose distinct downloaded chat models.")
    cfg = cfg or load_config()
    _check_endpoint(cfg.lemonade_url)
    app = cfg.root / "apps" / "hand-picked"
    samples = app / "samples"
    reference_path = samples / "test.jsonl"
    if dataset not in (None, "private", "public") or (test_path is not None and dataset is not None):
        raise ValueError("Choose one of the public, private, or custom datasets.")
    kind = "custom" if test_path is not None else dataset or ("private" if reference_path.is_file() else "public")
    path = (
        Path(test_path) if kind == "custom" else reference_path if kind == "private" else samples / "public_demo.jsonl"
    )
    try:
        contents = path.read_bytes()
    except FileNotFoundError:
        detail = "Add the private apps/hand-picked/samples/test.jsonl file, or choose the public demo."
        raise ValueError(detail if kind == "private" else f"The {kind} dataset could not be found.") from None
    fingerprint = hashlib.sha256(contents).hexdigest()
    decisions = _read_decisions(path.name, contents)
    fewshot_path = samples / "fewshot.jsonl"
    examples = _read_decisions(fewshot_path.name, fewshot_path.read_bytes())
    if {_item_key(row.item) for row in decisions} & {_item_key(row.item) for row in examples}:
        raise ValueError("Labelled evaluation rows overlap the harness examples. Use a separate evaluation dataset.")
    fewshot = []
    for item, expected, _ in examples:
        fewshot.extend([{"role": "user", "content": item}, {"role": "assistant", "content": json.dumps(expected)}])
    prompt_dir = app / "prompts"
    raw_prompt = (prompt_dir / "_raw.md").read_text(encoding="utf-8").strip()
    harness_prompt = (prompt_dir / "_harness.md").read_text(encoding="utf-8").strip()
    retry = (prompt_dir / "_retry.md").read_text(encoding="utf-8").strip()
    cloud = None
    if kind == "private":
        reference = json.loads((samples / "cloud_reference.json").read_text(encoding="utf-8"))
        score = reference["results"]["glm-5.3-flash (v1 prompt)"]
        if len(decisions) == score["rows"] and fingerprint == score.get("dataset_sha256"):
            cloud = {"both": score["both"], "measured": "2026-12-10"}

    installed = await asyncio.to_thread(available_models, cfg)
    sizes = {entry["id"]: entry["size_gb"] for entry in installed}
    for model in models:
        if model not in sizes:
            raise ValueError(f"{model} is not available as a downloaded direct local chat model.")
    results = []
    with llm.direct_transport():
        for model in models:
            raw = await asyncio.to_thread(_score, cfg, model, decisions, raw_prompt, fewshot=[], retry=None)
            harness = await asyncio.to_thread(
                _score, cfg, model, decisions, harness_prompt, fewshot=fewshot, retry=retry
            )
            raw.pop("exact_matches")
            if kind != "public":
                harness.pop("exact_matches")
            row = {
                "model": model,
                "ram_gb": sizes[model],
                "ram_source": "lemonade_model_size" if sizes[model] is not None else None,
                "raw": raw,
                "harness": harness,
            }
            results.append(row)
            if on_row is not None:
                await on_row(row)
    labels = {
        "public": "Public fictional decisions",
        "private": "Private labelled decisions",
        "custom": "Custom decisions",
    }
    return {
        "rows": len(decisions),
        "dataset": {"kind": kind, "label": labels[kind], "sha256": fingerprint},
        "models": results,
        "verdict": verdict(results, cloud),
        "cloud": cloud,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", help="Test only this model (repeat). Default: Hand Picked chooses")
    dataset = parser.add_mutually_exclusive_group()
    dataset.add_argument("--test-path", type=Path, help="Labelled JSONL decisions to score")
    dataset.add_argument("--dataset", choices=("public", "private"), help="Select the evaluation dataset")
    args = parser.parse_args()
    try:
        models = args.model or auto_candidates(load_config())
        result = asyncio.run(run(models, args.test_path, dataset=args.dataset))
    except (OSError, ValueError, llm.LemonadeError) as error:
        parser.exit(1, f"Hand Picked: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
