# Hand Picked benchmark

![Hand Picked compares local models against past sorting decisions and recommends the smallest qualifying model.](../../docs/images/hand-picked-workflow.webp)

[Project README and setup](../../README.md#run-the-benchmark) · [Browser UI](../../web/handpicked.html) · [Scorer](../../kit/capabilities/handpicked.py) · [Tests](../../tests/test_handpicked.py)

Hand Picked is a dedicated page served by the kit at `/handpicked.html`. Choose two downloaded local Lemonade chat models and score each with a short prompt and then with the harness. The page shows which model qualifies and how the two prompts performed.

The public demo contains ten fictional decisions written and labelled for this example. It covers Chrome tabs, downloads, and Claude sessions and uses all five actions. Its evaluation items are separate from the harness examples. No personal data or cloud model is needed.

## Use your own decisions

Create a JSONL file with one decision per line. Each record has a `messages` array ending with a `user` item and an `assistant` answer. Keep your test examples separate from the examples supplied to the model.

```json
{"messages":[{"role":"user","content":"App: Browser\nTitle: Fast local inference overview\nHost: example.org\nAllowed groups: Courses & cohort | AI & agents"},{"role":"assistant","content":"{\"action\":\"learn\",\"group\":\"AI & agents\"}"}]}
```

Allowed actions are `finish`, `learn`, `reference`, `archive`, and `quarantine_candidate`. The answer’s group must appear on the item’s `Allowed groups` line. The benchmark scores decisions without performing any of those actions.

From the repo root, set up Lemonade and download the candidates as described in the [project README](../../README.md#run-the-benchmark). Supply the IDs of models already downloaded and choose the public demo or a local path with your own labels.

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
