# Hand Picked

**Find the smallest local AI model that can do your job by testing it against choices you’ve already made.**

![Hand Picked workflow. Score local models on past sorting decisions, then recommend the smallest qualifying model.](docs/images/hand-picked-workflow.webp)

[Run the benchmark](#run-the-benchmark) · [Try the inbox demo](#try-the-inbox-demo) · [Pitch deck](pitch/pitch.html) · [Developer guide](KIT.md)

Built for Local Hack Berlin with AMD and Copernicus. The demo job is sorting browser tabs, downloads, and Claude sessions into an **action** and a **group**. For example, an inference tutorial might be marked **learn** and filed under **AI & agents**.

## How it works

| Step | What Hand Picked does |
| --- | --- |
| **Score the baseline** | Picks up to three downloaded chat models that fit in 70% of the RAM (the AMD GAIA rule) and runs them through local Lemonade on the same labelled decisions using a short prompt. |
| **Score with the harness** | Runs the same models again with sorting rules, 10 examples, a JSON schema, validation, and one retry for invalid output. An item counts as correct when both the action and group match. |
| **Recommend a model** | Chooses the smallest model by Lemonade’s reported size within five percentage points of both the best local score and the cloud reference, when available. If every local model falls more than five points below the reference, the app reports that the cloud scored higher. When size is missing for any of several eligible models, it reports insufficient evidence. |

The browser shows raw and guided accuracy, time per item, tokens per second, execution device, model size, and whether Lemonade enforced the response schema. Model size comes from Lemonade’s catalog. Hardware detection reports AMD NPU availability separately.

### Recorded reference runs

On 11 December 2026, Hand Picked compared two downloaded models on ten public fictional decisions. On an NVIDIA GTX 1650 Max-Q, Qwen3-0.6B matched both labels on 0/10 decisions with the raw prompt and 5/10 with the harness. Qwen3.5-2B went from 4/10 to 9/10. The scorer selected Qwen3.5-2B on this sample. [Run details](apps/hand-picked/RESULTS.md) · [Replay data](apps/hand-picked/samples/public_run.json)

| Run on 10 December 2026 | Decisions | Both correct |
| --- | ---: | ---: |
| Qwen3.5 4B Q4_K_M on an M4 Mac, with rules only | 60 | 43.3% |
| GLM 5.3 flash cloud reference, v1 rules | 48 | 58.3% |

The Mac run averaged **0.82 s/item** with **3,144 MB peak RSS**. The two runs used different test sets. The AMD two-model comparison is pending in this checkout. Hand Picked reads the saved cloud reference from disk and sends benchmark prompts only to local Lemonade. See the [benchmark notes](apps/hand-picked/README.md) and [cloud reference data](apps/hand-picked/samples/cloud_reference.json).

## Run the benchmark

From the repository root, set up the kit for your machine. First-time setup requires internet access and an authenticated GitHub CLI.

On the Linux demo PC, Lemonade already serves Qwen3-0.6B and Qwen3.5-2B. Start the Hand Picked inbox with `.venv/bin/python -m kit --profile cpu --app homebase`. This profile selects the installed 2B model for chat and vision. Lemonade controls placement and used the NVIDIA GPU in the public run.

<details open>
<summary><strong>Windows · Ryzen AI PC</strong></summary>

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 -Profile ryzen
lemonade pull Qwen3-0.6B-GGUF
lemonade pull Qwen3.5-2B-GGUF
.venv\Scripts\python -m kit --profile ryzen --app homebase
```

For a CPU-only Windows machine, use `cpu` in both profile arguments.

</details>

<details>
<summary><strong>macOS · Apple Silicon</strong></summary>

```bash
bash scripts/setup-mac.sh
lemonade pull Qwen3-0.6B-GGUF
lemonade pull Qwen3.5-2B-GGUF
.venv/bin/python -m kit --profile mac --app homebase
```

</details>

1. Open [Hand Picked on localhost](http://127.0.0.1:8000/handpicked.html). You do not choose a model: the page lists the models it will test and says why. Choose **Public demo decisions** to try ten fictional examples. For personal decisions, put your labelled file at `apps/hand-picked/samples/test.jsonl`; the page then uses **Your past decisions**. Git excludes that file. [Labelled row format and CLI](apps/hand-picked/README.md#use-your-own-decisions)
2. Select **Find my model**. Each model gets a row after its raw and guided passes finish. The verdict says which model to use and why.
3. Select **Play demo race** to replay the bundled ten-item comparison, or **Replay saved comparison** to review your last run. Both work with Lemonade stopped.

## Try the inbox demo

The **Hand Picked inbox** brings email, documents, and phone photos into a private workspace. The **helper** is a small window where you ask it for a task. Open the [helper](http://127.0.0.1:8000/pet.html) or the [inbox](http://127.0.0.1:8000/homebase.html) with the kit running. Both use the [bundled fictional household data](apps/homebase/samples/README.md).

![The helper beside a browser form with a request for an 11-night Lisbon packing list.](docs/images/miso-ask.webp)

| Ask the helper | What you can see |
| --- | --- |
| **What needs my attention today?** | A briefing that brings together items from the inbox. |
| **Draft a polite reply to my landlord.** | A draft you can review in the inbox. |
| **Make a packing list for Lisbon, 11 nights.** | A checklist and the `packing_list` call under **Tool trace**. |

Use **View routing** to see the model and selected skill groups. When a task needs permission, **Review in Hand Picked** opens the approval queue. The inbox can also require manual review for inbox types that its classifier has yet to handle reliably. This opt-in uses separately labelled inbox items. [Configure inbox trust](apps/homebase/HANDPICKED.md)

![The helper’s Lisbon result with the checklist, model, selected skill groups, and packing_list tool call.](docs/images/miso-result.webp)

[Inbox walkthrough](docs/homebase-demo.md) · [Benchmark implementation](kit/capabilities/handpicked.py) · [Kit setup and troubleshooting](KIT.md)

## Capabilities

Choose a built-in capability with `entry:` in an app's `app.yaml`:

| Capability | What it does |
|---|---|
| **Chat** (`chat`) | Answers text prompts with a local model. |
| **Document Q&A** (`docs`) | Reads PDFs, Office files, HTML, Markdown, and text; answers with cited passages. |
| **Vision** (`vision`) | Interprets an image and returns structured output, such as receipt or whiteboard data. |
| **Voice** (`voice`) | Transcribes speech, answers, and can speak the response aloud. |
| **Agents** (`agent`) | Lets a model use app-specific Python tools, showing each step. |
| **Image generation** (`imagegen`) | Creates images from text prompts. |
| **Grounded answers** (`grounded`) | Answers from an app's bundled reference and cites its sections. |
| **Vault** (`vault`) | Files and searches documents by meaning, keywords, or exact references; tracks deadlines and checks UBL/CII invoice totals. |
| **Data Q&A** (`data`) | Answers questions about CSV files with read-only SQL, rows, and charts. |

The kit adds shared tools and workflows across apps:

- **Local model selection:** Lemonade router, per-role model settings, performance counters, and a repeatable benchmark.
- **Tools and integrations:** calculator, dates, memory, image and document tools; MCP tools in and out; optional web search and browsing.
- **Image utilities:** OCR, QR and barcode reading, image editing, background removal, and face blurring.
- **Voice and output:** live captions, hands-free voice, runnable Python, Mermaid diagrams, and rendered formulas.
- **Privacy and safety:** offline guard by default, prompt-injection checks, approval gates, fenced browser access, and sandboxed agent files.
- **Interfaces:** browser app, prompt playground, phone access over local Wi-Fi, and a filterable capability explorer.

The [capability explorer](#capability-explorer) lists every app, tool, API route, and model requirement.

## Example apps

Eleven ready-to-run apps demonstrate the capabilities:

| App | Example |
|---|---|
| **Hand Picked inbox** | Private household inbox with routed tools and approval-gated actions. |
| **Study Buddy** | Ask questions about notes and PDFs, with cited answers or a quiz. |
| **Snap Sort** | Turn a receipt, whiteboard, or fridge photo into structured data. |
| **Voice Notes** | Record an idea and get a transcript, summary, and action items. |
| **Meeting Minutes** | Transcribe speakers and extract decisions and action items. |
| **Desk Agent** | Organize files inside an app sandbox. |
| **Web Agent** | Search and read public websites in a fenced browser (opt-in online mode). |
| **First Aid** | Give cited guidance from a bundled offline reference. |
| **Sentinel** | Triage phishing, prompt injection, and SSH logs locally. |
| **Vault** | File and search paperwork, track deadlines, and check UBL/CII e-invoice totals locally. |
| **Data Desk** | Explore a spreadsheet with read-only queries and charts. |

## Explore and build

### Capability explorer

Start the kit and open <http://127.0.0.1:8000/explorer.html> for a filterable guide to apps, tools, pages, API routes, and model requirements.

### Prompt playground

Open <http://127.0.0.1:8000/playground.html> to compare prompts or models side by side.

- **Make an app:** copy `apps/_template`, edit `app.yaml` and `prompts/*.md`, then run `python -m kit --app my-app`.
- **Add a capability:** implement `run(cfg, app, req)` in `kit/capabilities/`, register it, and add tests.

More details: [pitch deck](https://htmlpreview.github.io/?https://github.com/David-Dra/localhack-kit/blob/main/pitch/pitch.html) · [demo guide](docs/demo.md) · [design guide](docs/design-guide.md) · [dependency notes](docs/dependencies.md) · [team rules](AGENTS.md)

## Checks

```bash
.venv/bin/python -m pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m kit.smoke
```

Tests fake Lemonade and block network access. The smoke check uses the local Lemonade server and should print `PASS` for every check.
