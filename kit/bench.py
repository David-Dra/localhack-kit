"""Benchmark page (web/bench.html): the same graded tasks on every chat model, as a quality + speed leaderboard.

The tasks live in apps/_bench/suite.yaml (data, edited without touching code); every one is graded by code below, so a
score means the same on every run and machine. A run is: warm (load the model, timed apart), then one call per task,
each saved as a line in runs/bench/<run>.jsonl. The leaderboard takes the latest result of every (model, task) across
all runs, so a model benchmarked yesterday still ranks next to one run now.
Speed (tok/s, first token, device) comes from Lemonade's own /stats after each call, like every answer in the kit.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import statistics
import threading
from pathlib import Path

import yaml

from kit import llm, toolbox
from kit.apps import AppSpec, RunRequest
from kit.capabilities import agent
from kit.config import ROOT, Config, bench_models
from kit.prompts import render

SUITE_FILE = ROOT / "apps" / "_bench" / "suite.yaml"
MAX_TOKENS = 400
MAX_REPLY = 4000  # characters of a reply kept in runs/bench/ (400 tokens fit)
RUN_ID = re.compile(r"^\d{8}-\d{6}(-\d+)?$")
KINDS = ("tool", "no_tool", "number", "word", "json", "lines", "lipogram", "max_words")
_lock = threading.Lock()


# ---------- the suite ----------
def load_suite(path: Path = SUITE_FILE) -> dict:
    """{"categories": {key: title}, "tasks": [...]} with every task checked, so a typo fails loudly at load."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    cats = data.get("categories") or {}
    tasks = data.get("tasks") or []
    seen = set()
    for t in tasks:
        tid = t.get("id")
        if not tid or tid in seen:
            raise ValueError(f"{path.name}: every task needs a unique id (problem: {tid!r})")
        seen.add(tid)
        if t.get("category") not in cats:
            raise ValueError(f"{path.name}: task {tid} has unknown category {t.get('category')!r}")
        if not str(t.get("input") or "").strip():
            raise ValueError(f"{path.name}: task {tid} has no input")
        kind = (t.get("grade") or {}).get("kind")
        if kind not in KINDS:
            raise ValueError(f"{path.name}: task {tid} grade kind must be one of {', '.join(KINDS)}")
    return {"categories": dict(cats), "tasks": tasks}


def _task(suite: dict, task_id: str) -> dict:
    for t in suite["tasks"]:
        if t["id"] == task_id:
            return t
    raise ValueError(f"unknown task '{task_id}'")


# ---------- grading ----------
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _numbers(text: str) -> list[float]:
    return [float(n) for n in _NUM.findall(text.replace(",", ""))]


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s-]", "", str(text)).strip().casefold()


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))


def _strip_thinking(text: str) -> str:
    """The answer without reasoning. Some templates (LFM3 with thinking off) leak it without the opening <think>, so
    everything up to the last </think> goes."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    return text.rsplit("</think>", 1)[-1].strip()


def _arg_ok(rule: dict, value) -> bool:
    if "number" in rule:
        try:
            return _close(float(value), float(rule["number"]))
        except (TypeError, ValueError):
            return False
    if "contains" in rule:
        return str(rule["contains"]).casefold() in str(value).casefold()
    if "one_of" in rule:
        return str(value).strip().casefold() in [str(o).casefold() for o in rule["one_of"]]
    if "calc" in rule:
        try:
            result = toolbox.calculate(str(value)).rsplit("=", 1)[1]
            return _close(float(result), float(rule["calc"]))
        except (ValueError, IndexError):
            return False
    raise ValueError(f"unknown argument rule {rule}")


def _parse_json(text: str):
    """(value, clean): clean is False when it had to be dug out of fences or surrounding text."""
    t = text.strip()
    try:
        return json.loads(t), True
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL) or re.search(r"(\{.*\}|\[.*\])", t, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1)), False
        except json.JSONDecodeError:
            pass
    return None, False


def grade(task: dict, text: str, calls: list[dict], tool_names: set[str] | None = None) -> tuple[float, str]:
    """(score 0..1, why). `calls`: [{"name", "arguments" (JSON text)}] the model made as real tool calls."""
    g = task["grade"]
    kind = g["kind"]
    text = _strip_thinking(text or "")
    if kind == "tool":
        native = bool(calls)
        call = calls[0] if calls else None
        if call is None:
            written = agent.text_tool_call(text, {n: None for n in (tool_names or {g["name"]})})
            call = {"name": written[0], "arguments": written[1]} if written else None
        if call is None:
            return 0.0, "no tool call"
        if call["name"] != g["name"]:
            return 0.0, f"called {call['name']}, expected {g['name']}"
        try:
            args = json.loads(call["arguments"] or "{}")
        except json.JSONDecodeError:
            return 0.25, "right tool, arguments are not JSON"
        wrong = [k for k, rule in (g.get("args") or {}).items() if not _arg_ok(rule, args.get(k))]
        if wrong:
            return 0.25, f"right tool, wrong {', '.join(wrong)}: {json.dumps(args, ensure_ascii=False)}"
        if not native:
            return 0.75, "right call, but written as text instead of a tool call"
        return 1.0, f"{g['name']}({json.dumps(args, ensure_ascii=False)})"
    if kind == "no_tool":
        if calls:
            return 0.0, f"called {calls[0]['name']} for a question that needs no tool"
        hit = any(a.casefold() in text.casefold() for a in g["any"])
        return (1.0, "answered without tools") if hit else (0.5, "no tool, but the expected words are missing")
    if kind == "number":
        nums = _numbers(text)
        want = float(g["value"])
        if nums and all(_close(n, want) for n in nums):
            return 1.0, f"{g['value']}"
        if nums and _close(nums[-1], want):
            return 0.75, f"{g['value']}, but with its working instead of the number only"
        # The number somewhere else earns nothing: models restate the question ("17 sheep, all but 9...").
        return 0.0, f"expected {g['value']}" + (f", got {text.strip()[:40]!r}" if text.strip() else "")
    if kind == "word":
        want = _norm(g["answer"])
        got = _norm(text)
        if got == want:
            return 1.0, g["answer"]
        if re.search(rf"\b{re.escape(want)}\b", got):
            return 0.5, f"contains {g['answer']}, but says more"
        return 0.0, f"expected {g['answer']}"
    if kind == "json":
        value, clean = _parse_json(text)
        if value is None:
            return 0.0, "not JSON"
        factor = 1.0 if clean else 0.75
        note = "" if clean else " (had to be unwrapped)"
        if "list" in g:
            if not isinstance(value, list):
                return 0.0, "expected a JSON array"
            ok = sorted(_norm(v) for v in value) == sorted(_norm(v) for v in g["list"])
            return (factor, f"right list{note}") if ok else (0.0, f"wrong list: {value}")
        if not isinstance(value, dict):
            return 0.0, "expected a JSON object"
        fields = g["fields"]
        right = []
        for k, want in fields.items():
            got = value.get(k)
            if isinstance(want, bool):
                right.append(got is want)
            elif isinstance(want, int | float):
                right.append(isinstance(got, int | float) and not isinstance(got, bool) and _close(got, want))
            else:
                right.append(_norm(got or "") == _norm(want))
        share = sum(right) / len(fields)
        missed = [k for k, ok in zip(fields, right, strict=True) if not ok]
        return round(share * factor, 3), (f"wrong {', '.join(missed)}" if missed else "all fields right") + note
    if kind == "lines":
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        bullets = [ln for ln in lines if re.match(r"^([-*•]|\d+[.)])\s*", ln)]
        if len(lines) != g["count"]:
            return 0.0, f"{len(lines)} lines, expected {g['count']}"
        return (0.5, "right count, but with bullets or numbers") if bullets else (1.0, f"{g['count']} clean lines")
    if kind == "lipogram":
        words = len(text.split())
        has = g["letter"].casefold() in text.casefold()
        if has:
            return 0.0, f"uses the letter {g['letter']}"
        return (1.0, f"{words} words, no {g['letter']}") if words >= g["min_words"] else (0.0, f"only {words} words")
    if kind == "max_words":
        words = len(text.split())
        short = words <= g["max"]
        hit = any(a.casefold() in text.casefold() for a in g["any"])
        if short and hit:
            return 1.0, f"{words} words"
        if short or hit:
            return 0.5, f"{words} words" + ("" if hit else ", missing the key idea")
        return 0.0, f"{words} words, too long and missing the key idea"
    raise ValueError(f"unknown grade kind {kind}")


# ---------- models ----------
def models(cfg: Config) -> list[dict]:
    """Downloaded chat models with size and labels; `default` marks the ones the page ticks first."""
    picks = set(bench_models(cfg.root, cfg.profile)) | {cfg.models.get("chat", "")}
    out = []
    for m in llm.downloaded_model_info(cfg):
        labels = m["labels"]
        if labels is not None and "chat" not in labels:
            continue
        out.append(
            {
                "id": m["id"],
                "size_gb": m.get("size_gb"),
                "labels": labels or [],
                "tool_calling": labels is None or "tool-calling" in labels,
                "default": m["id"] in picks,
            }
        )
    return sorted(out, key=lambda m: (m["size_gb"] is None, m["size_gb"] or 0, m["id"]))


def _check_model(cfg: Config, model: str) -> None:
    if model not in {m["id"] for m in models(cfg)}:
        raise ValueError(
            f"{model} is not a downloaded chat model. Pull it first (lemonade pull {model}): "
            "the kit never lets Lemonade download a model while it runs."
        )


# ---------- running ----------
def _bench_tools(cfg: Config):
    """The toolbox the 🛠 switch offers (no photo, no documents), as schemas. Nothing is executed in a benchmark."""
    app = AppSpec(name="_bench", title="Benchmark", description="", entry="chat", ui="text", dir=SUITE_FILE.parent,
                  prompts=[])  # fmt: skip
    ctx = toolbox.Context(cfg, app, RunRequest())
    fns = (
        toolbox.BASIC + toolbox.memory_tools(ctx) + [f for f in toolbox.model_tools(ctx) if f.__name__ == "make_image"]
    )
    return [agent.tool_schema(f) for f in fns]


def new_run_id() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def _runs_dir(cfg: Config) -> Path:
    return cfg.root / "runs" / "bench"


def _save(cfg: Config, run: str, record: dict) -> None:
    if not RUN_ID.match(run):
        raise ValueError(f"bad run id '{run}'")
    folder = _runs_dir(cfg)
    with _lock:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{run}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def warm(cfg: Config, model: str, run: str | None = None) -> dict:
    """Load `model` with a 1-token call and time it, so the tasks after it measure warm speed."""
    _check_model(cfg, model)
    run = run or new_run_id()
    r = llm.chat(cfg, [{"role": "user", "content": "Reply with: ok"}], model=model, max_tokens=1)
    record = {"kind": "load", "run": run, "model": model, "load_s": round(r.ms / 1000, 2), "device": r.device,
              "backend": r.backend, "at": dt.datetime.now().isoformat(timespec="seconds")}  # fmt: skip
    _save(cfg, run, record)
    return record


def run_task(cfg: Config, model: str, task_id: str, run: str) -> dict:
    """One task on one model at temperature 0, graded and saved."""
    _check_model(cfg, model)
    suite = load_suite()
    task = _task(suite, task_id)
    messages = [{"role": "user", "content": str(task["input"]).strip()}]
    kw: dict = {"max_tokens": MAX_TOKENS, "temperature": 0}
    tool_names = None
    if task.get("tools"):
        today = dt.date.today()
        guide = render(toolbox.TOOLBOX_DIR, "tools", today=f"{today.isoformat()} ({today.strftime('%A')})", photo="no")
        messages.insert(0, {"role": "system", "content": guide})
        kw["tools"] = _bench_tools(cfg)
        tool_names = {t["function"]["name"] for t in kw["tools"]}
    try:
        r = llm.chat(cfg, messages, model=model, **kw)
    except llm.LemonadeError:
        raise
    except Exception as e:  # noqa: BLE001 - a model whose template rejects tools scores 0 here, the run goes on
        r = llm.Result(text="", ms=0, model=model, data={"error": str(e)[:300]})
    calls = r.data.get("tool_calls") or []
    score, why = grade(task, r.text, calls, tool_names)
    if r.data.get("error"):
        why = f"error: {r.data['error']}"
    record = {
        "kind": "task",
        "run": run,
        "model": model,
        "task": task_id,
        "category": task["category"],
        "score": score,
        "why": why,
        "reply": _strip_thinking(r.text)[:MAX_REPLY],  # kept whole enough to grade again (leaderboard)
        "error": r.data.get("error"),
        "calls": calls,
        "ms": r.ms,
        "ttft_s": r.ttft_s,
        "tokens_per_s": r.decode_tokens_per_s or r.tokens_per_s,
        "output_tokens": r.output_tokens,
        "device": r.device,
        "backend": r.backend,
        "at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    _save(cfg, run, record)
    return record


# ---------- results ----------
def records(cfg: Config) -> list[dict]:
    out = []
    folder = _runs_dir(cfg)
    if not folder.is_dir():
        return out
    for file in sorted(folder.glob("*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and rec.get("model"):
                out.append(rec)
    return out


def _median(values: list) -> float | None:
    vals = [v for v in values if isinstance(v, int | float)]
    return round(statistics.median(vals), 2) if vals else None


def leaderboard(cfg: Config) -> dict:
    """Per model: the latest result of each task (across runs), category means, overall, and speed.
    Saved replies are graded again with the suite as it is now, so a changed task or grader applies to old runs too
    (a changed `input` doesn't: re-run the task then)."""
    suite = load_suite()
    tasks = {t["id"]: t for t in suite["tasks"]}
    names = set(toolbox.CATALOG)
    latest: dict[tuple[str, str], dict] = {}
    loads: dict[str, dict] = {}
    for rec in records(cfg):  # files and lines are in time order: later wins
        if rec.get("kind") == "load":
            loads[rec["model"]] = rec
        elif rec.get("kind") == "task" and rec.get("task") in tasks:
            latest[(rec["model"], rec["task"])] = rec
    for rec in latest.values():
        task = tasks[rec["task"]]
        rec["category"] = task["category"]
        if not rec.get("error"):
            rec["score"], rec["why"] = grade(task, rec.get("reply") or "", rec.get("calls") or [], names)
    by_model: dict[str, list[dict]] = {}
    for (model, _), rec in latest.items():
        by_model.setdefault(model, []).append(rec)
    rows = []
    for model, recs in by_model.items():
        cats = {}
        for c in suite["categories"]:
            scores = [r["score"] for r in recs if r["category"] == c]
            cats[c] = round(sum(scores) / len(scores), 3) if scores else None
        present = [v for v in cats.values() if v is not None]
        load = loads.get(model) or {}
        rows.append(
            {
                "model": model,
                "overall": round(sum(present) / len(present), 3) if present else None,
                "categories": cats,
                "tasks": len(recs),
                "tokens_per_s": _median([r.get("tokens_per_s") for r in recs]),
                "ttft_s": _median([r.get("ttft_s") for r in recs]),
                "load_s": load.get("load_s"),
                "device": next((r["device"] for r in recs if r.get("device")), load.get("device")),
                "backend": next((r["backend"] for r in recs if r.get("backend")), load.get("backend")),
                "measured": max(r["at"] for r in recs),
                "results": sorted(recs, key=lambda r: [t["id"] for t in suite["tasks"]].index(r["task"])),
            }
        )
    rows.sort(key=lambda r: (-(r["overall"] or 0), -(r["tokens_per_s"] or 0)))
    return {"rows": rows, "total_tasks": len(suite["tasks"])}


def clear(cfg: Config) -> int:
    folder = _runs_dir(cfg)
    n = 0
    with _lock:
        for f in folder.glob("*.jsonl") if folder.is_dir() else []:
            f.unlink()
            n += 1
    return n


def page(cfg: Config) -> dict:
    suite = load_suite()
    out = {
        "categories": suite["categories"],
        "tasks": [
            {
                "id": t["id"],
                "category": t["category"],
                "input": str(t["input"]).strip(),
                "tools": bool(t.get("tools")),
                "grade": t["grade"],
            }  # fmt: skip
            for t in suite["tasks"]
        ],
        "models": [],
        "profile": cfg.profile,
    }
    try:
        out["models"] = models(cfg)
    except llm.LemonadeError as e:
        out["error"] = str(e)
    out.update(leaderboard(cfg))
    return out
