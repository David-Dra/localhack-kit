# Hand Picked

[![CI](https://github.com/David-Dra/localhack-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/David-Dra/localhack-kit/actions/workflows/ci.yml)

**A private inbox that runs on your laptop.** Hand Picked sorts emails, documents, and phone photos, then prepares reply drafts, payment QR codes, and calendar files for review. It is built with **localhack-kit**, where every model call goes to [Lemonade](https://lemonade-server.ai) on this machine. No cloud model APIs; sending or deleting waits for approval.

[Run the inbox demo](#run-the-inbox-demo) · [Capabilities](#capabilities) · [Model-selection benchmark](#model-selection-benchmark) · [Pitch deck PDF](pitch/pitch.pdf) · [2-minute script](pitch/pitch_script_2min.md)

<p align="center">
  <a href="docs/images/routing-run.png"><img src="docs/images/routing-run.png" alt="The routing view shows a request, local model, selected skill groups, tool calls, and answer" width="49%"></a>
  <a href="docs/images/routing-full-page.png"><img src="docs/images/routing-full-page.png" alt="The full routing page and Homebase tool catalog" width="49%"></a>
</p>

Hand Picked was built for Local Hack Berlin with AMD and Copernicus. The [Homebase inbox](#hand-picked-inbox-demo) uses AMD GAIA to select relevant tools and Lemonade to run the model locally. Review every proposed action before it is sent or applied.

## Run the inbox demo

Set up the machine and download its models first; models are never pulled at runtime.

**macOS**

```bash
gh repo clone David-Dra/localhack-kit ~/dev/localhack-kit
cd ~/dev/localhack-kit
bash scripts/setup-mac.sh
.venv/bin/python -m kit.smoke
.venv/bin/python -m kit --app homebase
```

**Windows** (PowerShell)

```powershell
gh repo clone David-Dra/localhack-kit; cd localhack-kit
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 -Profile ryzen
.venv\Scripts\python -m kit.smoke --profile ryzen
.venv\Scripts\python -m kit --profile ryzen --app homebase
```

Open <http://127.0.0.1:8000/homebase.html> and choose **Demo reel**, or open the [routing view](http://127.0.0.1:8000/routing.html) to follow the selected model, skill groups, and tool calls. Setup scripts explain and ask before installing prerequisites. See [macOS setup notes](docs/mac-setup.md), [machine profiles](profiles/), and the [hackathon-day guide](docs/hackathon-day.md) for more.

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
| **Vault** (`vault`) | Files documents, finds passages, and tracks deadlines. |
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
| **Homebase** | Private household inbox with routed tools and approval-gated actions. |
| **Study Buddy** | Ask questions about notes and PDFs, with cited answers or a quiz. |
| **Snap Sort** | Turn a receipt, whiteboard, or fridge photo into structured data. |
| **Voice Notes** | Record an idea and get a transcript, summary, and action items. |
| **Meeting Minutes** | Transcribe speakers and extract decisions and action items. |
| **Desk Agent** | Organize files inside an app sandbox. |
| **Web Agent** | Search and read public websites in a fenced browser (opt-in online mode). |
| **First Aid** | Give cited guidance from a bundled offline reference. |
| **Sentinel** | Triage phishing, prompt injection, and SSH logs locally. |
| **Vault** | File and search paperwork, including deadlines. |
| **Data Desk** | Explore a spreadsheet with read-only queries and charts. |

### Hand Picked inbox demo

Homebase brings household emails, documents, and phone photos into one timeline. Its 114 tools are organized into 18 skill groups; routing selects only the groups relevant to a request. It prepares drafts and files in its sandbox. Nothing is paid, and sending, deleting, cancelling, or quarantining requires approval. See the [demo walkthrough](docs/homebase-demo.md) and [approval flow](docs/demo.md).

## Model-selection benchmark

The benchmark uses past decisions to find the smallest local model that can do a specific job. The first job is sorting browser tabs, downloads, and Claude sessions into an action and a group.

| Stage | What it checks |
|---|---|
| Baseline | Score Qwen3.5 0.8B and 4B on the same labelled decisions with a short prompt. |
| Guided run | Add sorting rules, examples, a JSON schema, and one retry; require both labels to match. |
| Recommendation | Pick the smallest model within five percentage points of the best local score and saved cloud reference; report when local models fall short. |

The saved GLM 5.3 flash reference matched both labels on 58.3% of 48 decisions. The AMD comparison is pending. See the [benchmark design](apps/hand-picked/README.md) and [reference data](apps/hand-picked/samples/cloud_reference.json).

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
