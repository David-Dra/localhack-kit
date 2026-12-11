# Hand Picked

**Find the smallest local AI model that can do your job by testing it against choices you’ve already made.**

![Hand Picked workflow. Use past sorting decisions to score Qwen3.5 0.8B and 4B, then recommend the smallest qualifying model.](docs/images/hand-picked-workflow.webp)

[Run the benchmark](#run-the-benchmark) · [Try the inbox demo](#try-the-inbox-demo) · [Pitch deck](pitch/pitch.html) · [Developer guide](KIT.md)

Built for Local Hack Berlin with AMD and Copernicus. The demo job is sorting browser tabs, downloads, and Claude sessions into an **action** and a **group**. For example, an inference tutorial might be marked **learn** and filed under **AI & agents**.

## How it works

| Step | What Hand Picked does |
| --- | --- |
| **Score the baseline** | Runs two downloaded chat models through local Lemonade on the same labelled decisions using a short prompt. |
| **Score with the harness** | Runs both models again with sorting rules, 10 examples, a JSON schema, validation, and one retry for invalid output. An item counts as correct when both the action and group match. |
| **Recommend a model** | Chooses the smallest model by Lemonade’s reported size within five percentage points of both the best local score and the cloud reference, when available. If every local model falls more than five points below the reference, the app reports that the cloud scored higher. When size is missing for any of several eligible models, it reports insufficient evidence. |

The browser shows raw and guided accuracy, time per item, tokens per second, execution device, model size, and whether Lemonade enforced the response schema. Model size comes from Lemonade’s catalog. Hardware detection reports AMD NPU availability separately.

### Recorded reference runs

On 11 December 2026, the browser compared two downloaded models on ten public fictional decisions. On an NVIDIA GTX 1650 Max-Q, Qwen3-0.6B matched both labels on 0/10 decisions with the raw prompt and 5/10 with the harness. Qwen3.5-2B went from 4/10 to 9/10. The scorer selected Qwen3.5-2B on this sample. [Replay data](apps/hand-picked/samples/public_run.json)

| Run on 10 December 2026 | Decisions | Both correct |
| --- | ---: | ---: |
| Qwen3.5 4B Q4_K_M on an M4 Mac, with rules only | 60 | 43.3% |
| GLM 5.3 flash cloud reference, v1 rules | 48 | 58.3% |

The Mac run averaged **0.82 s/item** with **3,144 MB peak RSS**. The two runs used different test sets. The AMD two-model comparison is pending in this checkout. Hand Picked reads the saved cloud reference from disk and sends benchmark prompts only to local Lemonade. See the [benchmark notes](apps/hand-picked/README.md) and [cloud reference data](apps/hand-picked/samples/cloud_reference.json).

## Run the benchmark

From the repository root, set up the kit for your machine. First-time setup requires internet access and an authenticated GitHub CLI.

On the Linux demo PC, Lemonade already serves Qwen3-0.6B and Qwen3.5-2B. Start Homebase with `.venv/bin/python -m kit --profile cpu --app homebase`. This profile selects the installed 2B model for chat and vision. Lemonade controls placement and used the NVIDIA GPU in the public run.

<details open>
<summary><strong>Windows · Ryzen AI PC</strong></summary>

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 -Profile ryzen
lemonade pull Qwen3.5-0.8B-GGUF
lemonade pull Qwen3.5-4B-GGUF
.venv\Scripts\python -m kit --profile ryzen --app homebase
```

For a CPU-only Windows machine, use `cpu` in both profile arguments.

</details>

<details>
<summary><strong>macOS · Apple Silicon</strong></summary>

```bash
bash scripts/setup-mac.sh
lemonade pull Qwen3.5-0.8B-GGUF
lemonade pull Qwen3.5-4B-GGUF
.venv/bin/python -m kit --profile mac --app homebase
```

</details>

1. Open [Hand Picked on localhost](http://127.0.0.1:8000/handpicked.html). Choose two downloaded models and **Public demo decisions** to try ten fictional examples. For personal decisions, put your labelled file at `apps/hand-picked/samples/test.jsonl` and choose **Private labelled decisions**. Git excludes that file. [Labelled row format and CLI](apps/hand-picked/README.md#use-your-own-decisions)
2. Select **Run comparison**. Each model gets a row after its raw and guided passes finish.
3. Select **Replay saved comparison** to read the last successful run with Lemonade stopped. A fresh checkout replays the bundled public comparison.

## Try the inbox demo

**Homebase** brings email, documents, and phone photos into a private workspace. **Miso** is its local AI pet. Open [Miso](http://127.0.0.1:8000/pet.html) or [Homebase](http://127.0.0.1:8000/homebase.html) with the kit running. Both use the [bundled fictional household data](apps/homebase/samples/README.md).

![Miso beside a browser form with a request for an 11-night Lisbon packing list.](docs/images/miso-ask.webp)

| Ask Miso | What you can see |
| --- | --- |
| **What needs my attention today?** | A briefing that brings together items from the Homebase inbox. |
| **Draft a polite reply to my landlord.** | A draft you can review in Homebase. |
| **Make a packing list for Lisbon, 11 nights.** | A checklist and the `packing_list` call under **Tool trace**. |

Use **View routing** to see the model and selected skill groups. When a task needs permission, **Review in Homebase** opens the approval queue. Homebase can also require manual review for inbox types that its classifier has yet to handle reliably. This opt-in uses separately labelled inbox items. [Configure inbox trust](apps/homebase/HANDPICKED.md)

![Miso’s Lisbon result with the checklist, model, selected skill groups, and packing_list tool call.](docs/images/miso-result.webp)

[Homebase walkthrough](docs/homebase-demo.md) · [Benchmark implementation](kit/capabilities/handpicked.py) · [Kit setup and troubleshooting](KIT.md)
