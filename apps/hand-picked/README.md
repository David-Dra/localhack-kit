# Hand Picked benchmark

![Hand Picked compares local models against past sorting decisions and recommends the smallest qualifying model.](../../docs/images/hand-picked-workflow.webp)

[Project README and setup](../../README.md#run-the-benchmark) · [Browser UI](../../web/handpicked.html) · [Scorer](../../kit/capabilities/handpicked.py) · [Tests](../../tests/test_handpicked.py)

Hand Picked is a dedicated page served by the kit at `/handpicked.html`. The person does not choose a model. Hand Picked takes up to three downloaded local Lemonade chat models that fit in 70% of the RAM (the AMD GAIA rule), from the smallest to the largest, and scores each with a short prompt and then with the harness. The page says why it tests those models and why the verdict picked one.

The public demo contains ten fictional decisions written and labelled for this example. It covers Chrome tabs, downloads, and Claude sessions and uses all five actions. Its evaluation items are separate from the harness examples. No personal data or cloud model is needed.

## Use your own decisions

Create a JSONL file with one decision per line. Each record has a `messages` array ending with a `user` item and an `assistant` answer. Keep your test examples separate from the examples supplied to the model.

```json
{"messages":[{"role":"user","content":"App: Browser\nTitle: Fast local inference overview\nHost: example.org\nAllowed groups: Courses & cohort | AI & agents"},{"role":"assistant","content":"{\"action\":\"learn\",\"group\":\"AI & agents\"}"}]}
```

Allowed actions are `finish`, `learn`, `reference`, `archive`, and `quarantine_candidate`. The answer’s group must appear on the item’s `Allowed groups` line. The benchmark scores decisions without performing any of those actions.

From the repo root, set up Lemonade and download the candidates as described in the [project README](../../README.md#run-the-benchmark). Without `--model`, the CLI picks the models the same way the page does. Choose the public demo or a local path with your own labels.

```bash
.venv/bin/python -m kit.capabilities.handpicked --dataset public --model Qwen3.5-0.8B-GGUF --model Qwen3.5-4B-GGUF
.venv/bin/python -m kit.capabilities.handpicked --test-path /path/to/decisions.jsonl
```

On Windows use `.venv\Scripts\python`. Repeat `--model <downloaded-model-id>` to supply a different set of direct chat models. The CLI writes JSON with action, group, and exact-match scores, timing, reported device, and schema status. The browser’s replay button reads the saved aggregate from a successful browser run.

| Input | Purpose |
| --- | --- |
| [`samples/public_demo.jsonl`](samples/public_demo.jsonl) | Ten fictional evaluation items labelled by the authors. Use `--dataset public` to choose these. |
| `samples/test.jsonl` | Private 48-item reference set. Git ignores this path. Use `--dataset private` to require this file. |
| [`samples/fewshot.jsonl`](samples/fewshot.jsonl) | Ten training examples used by the harness. |
| [`samples/cloud_reference.json`](samples/cloud_reference.json) | Historical cloud measurements for the private cohort. The scorer includes a cloud verdict only after its stored reference SHA-256 matches the evaluation file. |
| [Raw prompt](prompts/_raw.md), [harness prompt](prompts/_harness.md), [retry prompt](prompts/_retry.md) | Baseline instruction, sorting rules, and validation feedback. |

## Reference measurements

| Run on 10 December 2026 | Rows | Action | Group | Both |
| --- | ---: | ---: | ---: | ---: |
| Qwen3.5 4B Q4_K_M, M4 Mac, rules without few-shot examples | 60 | 61.7% | 61.7% | 43.3% |
| GLM 5.3 flash, v1 | 48 | 79.2% | 72.9% | 58.3% |
| GLM 5.3 flash, v2 | 48 | 83.3% | 85.4% | 77.1% |

The Mac run averaged 0.82 s/item and reached 3,144 MB peak RSS. The Mac and cloud runs used different test sets. The v2 rules were revised after reviewing v1 test errors. The recorded v1 reference lacks a cohort fingerprint, so the scorer suppresses the cloud comparison until the reference owner supplies the exact source file's SHA-256 as `dataset_sha256` for that result.

## Record an AMD run

For the pitch handover, create `apps/hand-picked/RESULTS.md` from a completed run. Use one `KEY: value` line for each of `ROWS`, `MODEL_A`, `MODEL_B`, `A_RAW`, `A_HARNESS`, `B_RAW`, `B_HARNESS`, `A_SPEED`, `B_SPEED`, `A_RAM`, `B_RAM`, `HARNESS_PARTS`, and `VERDICT`. Include the date, machine, reported execution device, schema status, and whether Wi-Fi was on in the notes. Record unknown values as unknown.

The browser saves aggregate results in `runs/handpicked/last_run.json`, which Git ignores. Model size comes from Lemonade’s catalog and estimates the weight footprint. Seconds per item include retries and may include the first model load. Tokens per second use each completion’s output count and elapsed time. The device is shown when Lemonade consistently reports it during the benchmark.

## Verdict rule: the smallest model that is good enough
Hand Picked does not pick the best model overall. It picks the **smallest** model that does this job well enough. That saves RAM for other work, and a small model with a harness can match a bigger one.
- Good enough = harness "both" score within 5 points of the best local score, and not below the cloud score (58.3%) minus 5 points.
- Winner = the good-enough model with the least RAM. Show the RAM it saves compared with the biggest candidate.
- No local model is good enough: "Cloud is better here by N points".
- Show the cloud score as "measured 2026-12-10", in normal text size.
- Energy is not measured. Do not claim an energy number.
- Tab and download sorting is only the demo job. The same flow works for any job where the user has past choices.

## RESULTS.md format (the pitch deck reads these lines)
Write `apps/hand-picked/RESULTS.md` from a real run, one `KEY: value` line each, then a short notes section:
```
ROWS: 48 rows
MODEL_A: Qwen3.5-0.8B
MODEL_B: Qwen3.5-4B
A_RAW: 31.3 %
A_HARNESS: 52.1 %
B_RAW: 43.8 %
B_HARNESS: 56.3 %
A_SPEED: 0.3 s per item
B_SPEED: 0.8 s per item
A_RAM: 1.0 GB RAM
B_RAM: 3.1 GB RAM
HARNESS_PARTS: rules, 10 few-shot examples, a JSON schema and one retry
VERDICT: Local wins: Qwen3.5-0.8B, 2.1 GB less RAM
```
The numbers above are placeholders, not results. Use only the harness parts really built. Add: date, machine, device (NPU, GPU or CPU), schema enforced or not, Wi-Fi off or on.

## Rules
- Every number on screen and in the pitch comes from a real run, written to `RESULTS.md`.
- Fail closed: if a check cannot run, show "unknown", never "yes".
- Keep a recorded run as the demo fallback. No model downloads during the demo.
