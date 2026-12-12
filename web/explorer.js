// Capability explorer: every capability of the kit and how Lemonade works, as one filterable cheatsheet.
// The content is plain data below; tests/test_web.py checks that every capability entry, app, toolbox tool, kit API
// route and profile model is in it, so it can't quietly fall behind the code. `text` marks code in any string.
"use strict";

(() => {
  // ---------- profiles (profiles/*.yaml `models:`; tests keep them equal) ----------
  const PROFILES = {
    mac: {
      title: "mac: Apple Silicon, 16 GB (Metal)",
      models: {
        chat: "Qwen3-4B-Instruct-2507-GGUF", vision: "Qwen3-VL-4B-Instruct-GGUF", embed: "Qwen3-Embedding-0.6B-GGUF",
        rerank: "bge-reranker-v2-m3-GGUF", stt: "Whisper-Small", tts: "kokoro-v1", image: "SD-Turbo-GGUF",
        edit: "Flux-2-Klein-4B-GGUF",
      },
    },
    ryzen: {
      title: "ryzen: AMD Ryzen AI laptop (chat and vision on the NPU)",
      models: {
        chat: "Qwen3-4B-Instruct-2507-NPU", vision: "Qwen3-VL-4B-Instruct-NPU", embed: "Qwen3-Embedding-0.6B-GGUF",
        rerank: "bge-reranker-v2-m3-GGUF", stt: "Whisper-Small", tts: "kokoro-v1", image: "SD-Turbo-GGUF",
      },
    },
    cpu: {
      title: "cpu: any other machine (small models, slow pictures)",
      models: {
        chat: "Qwen3.5-2B-GGUF", vision: "Qwen3.5-2B-GGUF", embed: "nomic-embed-text-v1-GGUF",
        rerank: "jina-reranker-v1-tiny-en-GGUF", stt: "Whisper-Base", tts: "kokoro-v1", image: "SD-Turbo-GGUF",
      },
    },
  };
  const ROLE_NAMES = { chat: "chat", vision: "vision", embed: "embed", rerank: "rerank", stt: "speech in", tts: "speech out",
    image: "image", edit: "edit" };

  // ---------- cheatsheet groups ----------
  // card fields: icon, name, line (one sentence), how (where in the page), api, files, roles (role names; "?" =
  // optional), setup (what setup fetches), more (anything else). Every field but icon/name/line is optional.
  const GROUPS = [
    {
      id: "entries", title: "App types", intro: "An app picks one with `entry:` in its `app.yaml` and an input widget with `ui:`. All run through `POST /api/apps/{name}/run` unless noted.",
      items: [
        { icon: "💬", name: "chat", line: "Text in, text out, with saved sessions and a model per session.",
          how: "`entry: chat`, `ui: text`. Prompt in `prompts/system.md` with `{{input}}`.", files: "`kit/capabilities/chat.py`", roles: ["chat"],
          more: "↻ another model asks the same question with a second model; ⬇ Export saves the session as Markdown." },
        { icon: "📄", name: "docs", line: "Your PDFs, Word, PowerPoint, Excel, HTML or notes plus a question: an answer citing the excerpts it used.",
          how: "`entry: docs`, `ui: docs`. Drop files, then ask. Example: study-buddy.", api: "`POST /api/apps/{name}/docs` (upload), `GET`/`DELETE /api/apps/{name}/docs`",
          files: "`kit/capabilities/docs.py`, `kit/ocr.py`", roles: ["chat", "embed", "rerank?", "vision?"],
          setup: "OCR models (`fetch_vendor.py ocr`)",
          more: "Office files via markitdown. Scanned pages: fast OCR first, the vision model when OCR isn't sure (up to 20 pages per file). Stored in `runs/docs.sqlite` with the session (sqlite-vec), so a restart keeps them. Search by embedding, then the reranker keeps the best: \"Sources (reranked)\"." },
        { icon: "📷", name: "vision", line: "Photo plus prompt: JSON out, its `summary` shown as the answer.",
          how: "`entry: vision`, `ui: image`. Example: snap-sort (receipt, whiteboard, fridge prompts).", files: "`kit/capabilities/vision.py`", roles: ["vision"],
          more: "A `prompts/<name>.schema.json` next to the prompt makes Lemonade hold the answer to that schema while it writes (a `{ } schema` chip shows it)." },
        { icon: "🎙", name: "voice", line: "Speech in: transcript, answer and a spoken answer.",
          how: "`entry: voice`, `ui: audio`. Record or upload. `speakers: auto` splits by speaker first.", api: "`POST /api/apps/{name}/audio` (WAV)",
          files: "`kit/capabilities/voice.py`, `kit/diarize.py`", roles: ["stt", "chat", "tts"], setup: "speaker models (`fetch_vendor.py diarize`)",
          more: "Lemonade's Whisper takes WAV only; the page converts recordings to 16 kHz WAV in the browser." },
        { icon: "🤖", name: "agent", line: "The model calls your Python functions (`tools.py`) until it is done; every step is shown.",
          how: "`entry: agent`, `ui: text`. `TOOLS = [...]` in `apps/<name>/tools.py`. `agent_backend: auto | gaia | openai`, `max_steps: 8`.",
          files: "`kit/capabilities/agent.py`", roles: ["chat (needs tool-calling)"],
          more: "Uses AMD GAIA when installed (`pip install amd-gaia`), else a built-in tool-calling loop. Type hints and the docstring's `Args:` become the tool schema. Keep files inside `apps/<name>/sandbox/` (see `safe_path`)." },
        { icon: "🎨", name: "imagegen", line: "A description in, one generated picture out.",
          how: "`entry: imagegen`, `ui: text`, `image_size: 512x512`. No example app uses it; 🛠 `make_image` does the same in any app.",
          files: "`kit/capabilities/imagegen.py`", roles: ["image"] },
        { icon: "🩹", name: "grounded", line: "Answers only from a reference the app ships in `knowledge/`, citing `[S3]`-style sections.",
          how: "`entry: grounded`. `grounding: auto | cag | rag`, `cag_max_tokens`, `top_k`. The prompt needs `{{context}}`. Example: first-aid.",
          files: "`kit/capabilities/grounded.py`", roles: ["chat", "embed (rag)", "rerank?"],
          more: "CAG puts the whole reference in a fixed prompt prefix that Lemonade keeps in its KV cache, so after the first question it costs almost nothing. RAG retrieves sections by embedding when the reference is too big." },
        { icon: "🗄", name: "vault", line: "Files dropped documents into named folders, finds them again, and tracks deadlines.",
          how: "`entry: vault`, `ui: vault`. Example: vault.", api: "`/api/apps/{name}/vault` (file, list), `/vault/search`, `/vault/upcoming`, `/vault/{doc_id}`",
          files: "`kit/capabilities/vault.py`, `kit/injection.py`", roles: ["chat", "vision (photos)", "embed", "rerank?"],
          setup: "injection classifier (`fetch_vendor.py injection`)",
          more: "Inbox: files copied into `apps/vault/sandbox/Inbox/` are filed by the running kit; refused ones go to `Inbox/failed/`. The model copies periods (\"warranty 2 years\") and the kit computes the dates." },
        { icon: "📊", name: "data", line: "Questions about a CSV: the model writes one SELECT, a read-only guard runs it, you get answer, SQL, rows and a chart.",
          how: "`entry: data`, `ui: table`. Prompts need `{{schema}}` plus `_fix.md` and `_answer.md`. Example: data-desk.",
          api: "`POST /api/apps/{name}/tables` (CSV/TSV), `POST /tables/sample`, `GET`/`DELETE /tables`", files: "`kit/capabilities/data.py`", roles: ["chat"],
          more: "In-memory SQLite per session. AMD GAIA's read-only authorizer when installed, else the kit's own: writes are refused by SQLite itself (🛡 blocked). Row cap, 5 s limit, one automatic fix of a failing query." },
      ],
    },
    {
      id: "apps", title: "Example apps", intro: "Eleven working apps in `apps/`. Switch with the App picker, or start one: `python -m kit --app snap-sort`.",
      items: [
        { icon: "📚", name: "study-buddy", line: "Drop PDFs or notes, ask with cited answers, or pick the quiz prompt.", how: "`docs`. Prompts: system, quiz.", roles: ["chat", "embed", "rerank?"] },
        { icon: "🧾", name: "snap-sort", line: "Photo of a receipt, whiteboard or fridge: structured JSON and a short summary.", how: "`vision`. Prompts: system, receipt, whiteboard (each with a schema).", roles: ["vision"] },
        { icon: "📝", name: "voice-notes", line: "Record a thought: transcript, summary and action items, read back to you.", how: "`voice`.", roles: ["stt", "chat", "tts"] },
        { icon: "👥", name: "meeting-minutes", line: "Who said what, decisions, open questions and each person's action items.", how: "`voice`, `speakers: auto`. ▶ Try standup plays a two-voice sample.", roles: ["stt", "chat", "tts"], setup: "`fetch_vendor.py diarize` (~32 MB)" },
        { icon: "🗂", name: "desk-agent", line: "Sorts, reads and writes files, only inside its sandbox.", how: "`agent`. Tools: `list_files`, `read_file`, `write_file`, `move_file`.", roles: ["chat"] },
        { icon: "🏠", name: "homebase", line: "One private inbox for emails, documents and phone photos: sorts each item and prepares drafts, never sends.", how: "`agent`, `tool_routing: true`: the model first picks 1-3 skill groups (`skills/*.py`), then works with only those tools.", roles: ["chat"] },
        { icon: "🌐", name: "web-agent", line: "Browses public sites in a fenced headless Chrome and answers with the URL.", how: "`agent`. Needs `python -m kit --online` and Google Chrome. Tools: `open_page`, `read_page`, `click`, `type_text`, `go_back`, `screenshot`.", roles: ["chat"],
          more: "Every connection goes through the kit's fence proxy (`kit/browser.py`): public HTTPS only, no downloads, never types passwords." },
        { icon: "🌬", name: "wind", line: "Many agents at once in the background: research, sort sandbox files, draft emails you send yourself.", how: "`agent`, run by the pool (`kit/pool.py`, `/api/pool`). Tools: the web-agent's and desk-agent's, plus `draft_email` (needs your yes).", roles: ["chat"] },
        { icon: "⛑", name: "first-aid", line: "Offline first-aid steps from a bundled reference, each citing its section, plus when to get help.", how: "`grounded` (CAG). Hands-free: 🎙, say what happened, hear the steps.", roles: ["chat"],
          more: "Not a substitute for training; have a professional review the reference." },
        { icon: "🛡", name: "sentinel", line: "Offline security triage: phishing and prompt-injection checks, SSH log triage, defanged reports.", how: "`agent`. Tools: `list_evidence`, `read_evidence`, `scan_file`, `scan_text`, `triage_log`, `write_report`. Prompt `injection` checks text before it goes to another AI.", roles: ["chat"], setup: "injection classifier" },
        { icon: "🗄", name: "vault", line: "An always-on archive: files, names and finds paperwork, warranties and deadlines.", how: "`vault`. ⏰ Coming up; Inbox folder; demo files in `apps/vault/samples/`.", roles: ["chat", "vision", "embed", "rerank?"] },
        { icon: "📈", name: "data-desk", line: "Plain-word questions about a spreadsheet; SQL, rows and a chart.", how: "`data`. Try the sample: six months of expenses.", roles: ["chat"] },
      ],
    },
    {
      id: "blocks", title: "Building blocks in every app", intro: "Buttons and features the page adds to every app that fits; nothing to build.",
      items: [
        { icon: "🛠", name: "Tools switch", line: "Lets the model call shared tools (calculate, dates, images, documents, …); every call is listed under the answer.",
          how: "🛠 Tools next to Send. `toolbox: all | none | [calculate, recall]` in `app.yaml`; ⚙ Settings → Tools turns single tools off.",
          api: "`GET /api/apps/{name}/toolbox`", files: "`kit/toolbox.py`, `apps/_toolbox/prompts/tools.md`", roles: ["chat (tool-calling)"],
          more: "A small model that writes a call as text (`make_image({...})`) still gets it run. See the 🛠 Tools table below." },
        { icon: "🎙", name: "Dictation and 🔊 Listen", line: "Speak instead of typing; hear any answer read aloud, on this machine.",
          how: "🎙 next to Send; 🔊 Listen on an answer. `hands_free: true` sends after dictation and reads the answer.", api: "`POST /api/apps/{name}/transcribe` (WAV), `POST /api/apps/{name}/speak`",
          roles: ["stt", "tts"] },
        { icon: "💬", name: "Live captions", line: "Words appear while you speak.", how: "Automatic when the stt model has Lemonade's `realtime-transcription` label.",
          api: "WebSocket `/api/realtime` (relayed to Lemonade's realtime port)", files: "`kit/realtime.py`", roles: ["stt"] },
        { icon: "👂", name: "Hands-free and wake word", line: "The mic stays on; when you stop talking it sends, answers aloud, and listens again.",
          how: "👂 next to 🎙. Tick \"Hey Jarvis\" first to only send questions that start with the wake word.", api: "WebSocket `/api/wake`",
          files: "`web/handsfree.js`, `kit/wake.py`", roles: ["stt", "tts"], setup: "`fetch_vendor.py vad wakeword`",
          more: "Silero VAD in the page; openWakeWord models are CC BY-NC-SA 4.0 (non-commercial). On a phone it needs `--lan` (https)." },
        { icon: "▶", name: "Run Python", line: "A ```python block in an answer gets ▶ Run: Pyodide in your browser, plots shown under the code.",
          how: "▶ Run, ⏹ Stop (or 60 s), 🩹 Fix it on an error.", files: "`web/run.js`, `web/run-worker.js`", setup: "`fetch_vendor.py pyodide`",
          more: "The worker can load only `web/vendor/pyodide`: no kit API, no files, no internet." },
        { icon: "📐", name: "Diagrams and formulas", line: "```mermaid blocks become diagrams (⬇ SVG); `$$…$$` and `\\(…\\)` become formulas.",
          how: "Automatic on answers in the app page and playground.", files: "`web/diagrams.js`", setup: "`fetch_vendor.py diagrams`",
          more: "Mermaid strict mode, KaTeX with trust off: a model can't inject links or HTML that way." },
        { icon: "✂", name: "Cut out", line: "Removes a picture's background on this machine (~1-2 s); transparent PNG to download.",
          how: "✂ on every picture; with 🛠: \"make it a sticker\".", api: "`POST /api/cutout`", files: "`kit/cutout.py`", setup: "`fetch_vendor.py cutout` (~180 MB)" },
        { icon: "🙈", name: "Blur faces", line: "Pixelates every face and drops the photo's GPS and camera metadata.",
          how: "🙈 on every picture and on an attached photo; with 🛠: \"blur the faces so I can share it\".", api: "`POST /api/faces`", files: "`kit/faces.py`", setup: "`fetch_vendor.py faces`" },
        { icon: "✏️", name: "Edit a picture", line: "Type what should change; the edit model changes only that (512x512, ~50-70 s on a MacBook Air M4).",
          how: "✏️ Edit on every picture and on an attached photo; with 🛠: \"make the sky purple\".", api: "`GET`/`POST /api/edit`",
          files: "`kit/edit.py`", roles: ["edit"],
          more: "The kit unloads the chat model before an edit, so 16 GB doesn't swap. The profile registers a quantized Flux.2 Klein 4B (5.5 GB) as a `custom:` model." },
        { icon: "🔤", name: "Fast OCR", line: "Reads printed text in a photo in well under a second (PP-OCRv5).",
          how: "Scanned PDF pages in docs apps; with 🛠 the `read_text` tool on the attached photo.", files: "`kit/ocr.py`", setup: "`fetch_vendor.py ocr` (~20 MB)" },
        { icon: "🔳", name: "QR codes and barcodes", line: "Every code in an attached photo, read in the browser; the exact text goes with the question.",
          how: "Automatic on an attached photo: chips under it (a Wi-Fi QR shows network and password).", files: "`web/barcode.js`", setup: "`fetch_vendor.py barcode`" },
        { icon: "🖥", name: "Ask about my screen", line: "One still frame of a shared screen, window or tab becomes the picture; sharing stops at once.",
          how: "🖥 Screen in apps that take a photo (desktop browsers)." },
        { icon: "{ }", name: "JSON schema answers", line: "The answer always parses: Lemonade holds the model to your schema while it writes.",
          how: "`prompts/<name>.schema.json` next to `<name>.md` (vision and voice apps).", roles: ["vision or chat"] },
        { icon: "🗂", name: "Sessions, rerun, export", line: "Every question and answer is saved per app; reopen, compare with another model, export.",
          how: "Sidebar sessions, + New session; ↻ another model… on an answer; ⬇ Export as Markdown.",
          api: "`/api/apps/{name}/sessions`, `/api/apps/{name}/sessions/{sid}`, `/api/apps/{name}/models`", files: "`kit/sessions.py`, `runs/sessions/<app>/`" },
        { icon: "⚠", name: "Injection checks", line: "Patterns plus ProtectAI's DeBERTa-v3 classifier flag text that tries to steer an AI.",
          how: "On pages (read_url, web-agent), vault documents and sentinel evidence; hits get ⚠ and are marked untrusted.", files: "`kit/injection.py`",
          setup: "`fetch_vendor.py injection` (~740 MB); without it the patterns work alone", more: "English only; a second layer, not a guarantee." },
        { icon: "🌐", name: "Web tools (opt-in)", line: "`read_url` and `web_search` (a private SearXNG), only with `--online`.",
          how: "`python -m kit --online`; SearXNG: `docker compose --profile web up -d searxng`.", files: "`kit/web.py`",
          more: "read_url refuses loopback, private and link-local addresses at every redirect. The 🔒 chip turns into 🌐 Online." },
        { icon: "🔌", name: "MCP, both ways", line: "In: MCP servers' tools join 🛠. Out: the kit's tools and local models for any MCP client.",
          how: "In: `mcp_servers:` in `config.yaml`. Out: a stdio server, command `.venv/bin/python`, args `-m kit.mcp_tools`.", files: "`kit/mcp_tools.py`",
          more: "Out offers calculate, units, dates, `ask_local_model` and `list_local_models`. An MCP server runs with your rights: list only ones you trust." },
      ],
    },
    {
      id: "tools", kind: "table", title: "🛠 Tools", intro: "What the model can call when 🛠 Tools is on (`kit/toolbox.py`). Agent apps get these next to their own `tools.py`.",
      head: ["Tool", "What it does", "Needs"],
      rows: [
        ["`calculate`", "Exact math", ""],
        ["`convert_units`", "Units: length, weight, cooking, speed, data, temperature", ""],
        ["`current_time`", "Today's date and the time", ""],
        ["`days_until`", "Days until (or between) dates", ""],
        ["`add_days`", "A date plus or minus days", ""],
        ["`remember`", "Save a note for this app (`runs/memory/`)", ""],
        ["`recall`", "Look up saved notes", ""],
        ["`make_image`", "Draw a picture", "image model"],
        ["`cut_out`", "✂ Remove the background of the photo or a drawn picture", "cut-out model"],
        ["`blur_faces`", "🙈 Pixelate the faces in the photo", "face model"],
        ["`edit_image`", "✏️ Change the photo or a drawn picture as told", "edit model"],
        ["`read_text`", "🔤 Read the exact text in the photo", "OCR models"],
        ["`look_at_image`", "Ask the vision model about the attached photo (\"split this receipt 3 ways\")", "vision model"],
        ["`search_documents`", "Search this session's uploaded documents", "docs apps"],
        ["`read_url`", "Read a web page's main text", "`--online`"],
        ["`web_search`", "Search the web through a local SearXNG", "`--online` + SearXNG"],
        ["`mcp`", "Tools from MCP servers, named `<server>_<tool>`", "`mcp_servers:` in config.yaml"],
      ],
    },
    {
      id: "platform", title: "Pages and platform", intro: "Around the apps: the other pages, what keeps data on the machine, and team tools.",
      items: [
        { icon: "🏠", name: "Hand Picked page", line: "A private inbox: emails, documents and photos in one timeline, each with an action card; 114 tools in 18 groups.",
          how: "`python -m kit --app homebase`, then `/homebase.html`: ask box, inbox timeline, tool wall, ▶ Demo reel. Nothing is sent or paid.",
          api: "`GET /api/homebase/tools`, `GET /api/homebase/feed`, `GET /api/homebase/demo`", files: "`web/homebase.html`, `apps/homebase/`" },
        { icon: "🧪", name: "Prompt playground", line: "Two prompts or two models on the same input, side by side, with time and tokens.",
          how: "`/playground.html`. Prompts reload on every request: edit the `.md`, press Run again.", api: "`POST /api/playground`, `GET /api/playground/log`", files: "`kit/playground.py`, `runs/log.jsonl`" },
        { icon: "⚙", name: "Settings", line: "Profile, the model per role, thinking, voice, tools, router and start page, applied at once.",
          how: "`/settings.html`. Saved to `runs/settings.json` (this machine only). Order: profile < config.yaml < settings page < env vars and flags.", api: "`GET`/`PUT /api/settings`", files: "`kit/settings.py`" },
        { icon: "⚡", name: "Performance", line: "Lemonade's live counters (speed, first token, KV-cache reuse, requests, router decisions) and a side-by-side speed run.",
          how: "`/performance.html`. Also lists Lemonade's runtimes: running here, installable, or needing other hardware.", api: "`GET /api/perf`, `GET /api/perf/live`, `POST /api/perf/bench`", files: "`kit/perf.py`" },
        { icon: "🏁", name: "Benchmark", line: "16 graded tasks (tool calls, JSON, math and logic, instructions) on every model you tick; quality vs speed.",
          how: "`/bench.html`. Code grades each reply, not another model. Add tasks in `apps/_bench/suite.yaml`.", api: "`GET /api/bench`, `POST /api/bench/warm`, `POST /api/bench/task`, `GET`/`DELETE /api/bench/results`",
          files: "`kit/bench.py`, `runs/bench/`" },
        { icon: "↪", name: "Lemonade router", line: "One model name, `user.Kit-Router`, that picks a model per prompt: photos → vision, medical → MedGemma, hard → reasoning, else chat.",
          how: "Pick it as the chat model; each answer shows the rule that won (`↪ medical-to-medgemma`). ⚙ Settings → Router explains a test prompt.",
          api: "`GET /api/router`, `POST /api/router/register`, `POST /api/router/explain`", files: "`kit/router.py`, `router:` in the profile",
          more: "Registered by setup or `python -m kit.router` from models already downloaded; an optional route whose model is missing is left out." },
        { icon: "🖧", name: "Hardware chip", line: "Where models run: processor, NPU / GPU / CPU (with why one is missing), and every loaded model with its device.",
          how: "⚡ chip in the top bar; every answer shows device, backend, first token and tok/s.", api: "`GET /api/hardware`", files: "`kit/hardware.py`" },
        { icon: "🔒", name: "Offline guard", line: "The kit's process refuses every outbound connection except this machine, the local network and Lemonade.",
          how: "🔒 Offline chip with a count of blocked attempts. `--online` or `LOCALHACK_OFFLINE=0` turns it off (the chip says so).", files: "`kit/offline.py`",
          more: "`kit.smoke` checks it, so every other PASS was earned without the internet." },
        { icon: "📱", name: "Phone (LAN mode)", line: "Open the kit from a phone on the same Wi-Fi: HTTPS, an access token, a QR code.",
          how: "`python -m kit --lan`, or 📱 Phone on the page. The phone warns about the self-signed certificate once.", api: "`GET /api/access`", files: "`kit/access.py`, `runs/access-token`, `runs/tls/`",
          more: "Add to Home Screen opens it full-screen like an app. No service worker: nothing is cached. Delete `runs/access-token` and restart to lock out every phone." },
        { icon: "⌘", name: "Command palette", line: "⌘K / Ctrl+K: open any app or page, switch theme, pick a model or prompt, toggle 🛠, new session, export.",
          how: "⌘K anywhere; `?` lists shortcuts; `/` jumps to the question box.", files: "`web/common.js`" },
        { icon: "✅", name: "Smoke test", line: "Proves this machine works: Lemonade, every profile model, one call per capability, the offline guard.",
          how: "`.venv/bin/python -m kit.smoke`: every line PASS (INFO lines are fine).", files: "`kit/smoke.py`" },
        { icon: "🐳", name: "Docker (optional)", line: "The kit in a container; Lemonade stays on the machine (it needs the GPU or NPU).",
          how: "`docker compose up --build`; `WITH_GAIA=1` adds GAIA.", files: "`Dockerfile`, `compose.yaml`" },
        { icon: "📌", name: "Team board", line: "One pinned GitHub issue as the team's message board.",
          how: "`tools/board unread`, `tools/board post \"[Lena's agent] claimed #12 (apps/snap-sort)\"`, `tools/board wait`.", files: "`tools/board`, `tools/board.ps1`" },
        { icon: "🧱", name: "Guard and hooks", line: "Blocks risky agent commands (git add -A, piped test-then-commit, sed -i on code); hooks run ruff and reject co-author lines.",
          how: "Any agent harness: `sh tools/py.sh tools/guard.py --command \"<cmd>\"` before each command.", files: "`tools/guard.py`, `.githooks/`" },
        { icon: "🌱", name: "New checkout", line: "A fresh clone or worktree ready to code: venv, dev requirements, git hooks.",
          how: "`bash scripts/worktree-setup.sh`. The full machine setup (Lemonade, models, browser files) is `scripts/setup-mac.sh` / `setup-windows.ps1`." },
      ],
    },
    {
      id: "api", kind: "table", title: "Kit API", intro: "The kit's own HTTP API on `http://127.0.0.1:8000` (interactive docs: `/api/docs`). In LAN mode every call needs the token (`Authorization: Bearer <token>`).",
      head: ["Route", "What it does"],
      rows: [
        ["`GET /api/health`", "Lemonade reachable, profile, models per role, missing models, offline guard"],
        ["`GET /api/hardware`", "Processor, devices, loaded models"],
        ["`GET /api/handpicked/options`", "Downloaded local comparison models and available datasets"],
        ["`GET /api/handpicked/status`", "Completed model rows from the active comparison"],
        ["`POST /api/handpicked/run`", "Score selected local models on labelled decisions"],
        ["`GET /api/handpicked/replay`", "Replay the last comparison or the bundled public run"],
        ["`POST /api/miso/run`", "Run a household task with Hand Picked"],
        ["`GET /api/access`", "LAN mode status and phone links (this machine only)"],
        ["`GET /api/apps`", "Every app, the default app and the profile"],
        ["`GET /api/apps/{name}`", "One app's settings and prompts"],
        ["`POST /api/apps/{name}/run`", "Ask: `{input, prompt, model, image, session, tools}`"],
        ["`GET /api/apps/{name}/sessions`", "Saved sessions"],
        ["`POST /api/apps/{name}/sessions`", "A new session"],
        ["`GET /api/apps/{name}/sessions/{sid}`", "One session's messages"],
        ["`PATCH /api/apps/{name}/sessions/{sid}`", "Rename a session or pin its model: `{title, model}`"],
        ["`DELETE /api/apps/{name}/sessions/{sid}`", "Delete a session (and its documents)"],
        ["`GET /api/apps/{name}/models`", "Downloaded models that fit the app"],
        ["`GET /api/apps/{name}/toolbox`", "The 🛠 tools this app offers"],
        ["`DELETE /api/apps/{name}/memory`", "Forget the app's remembered notes"],
        ["`POST /api/apps/{name}/docs`", "Upload documents (docs apps)"],
        ["`GET /api/apps/{name}/docs`", "Documents in the session"],
        ["`DELETE /api/apps/{name}/docs`", "Remove the session's documents"],
        ["`POST /api/apps/{name}/tables`", "Upload CSV/TSV (data apps)"],
        ["`POST /api/apps/{name}/tables/sample`", "Load a sample table"],
        ["`GET /api/apps/{name}/tables`", "Tables in the session"],
        ["`DELETE /api/apps/{name}/tables`", "Drop the session's tables"],
        ["`POST /api/apps/{name}/audio`", "Voice pipeline: WAV in, transcript, answer, speech"],
        ["`GET /api/apps/{name}/audio-samples`", "Sample recordings (▶ Try)"],
        ["`GET /api/apps/{name}/audio-samples/{sample}`", "One sample recording"],
        ["`POST /api/apps/{name}/transcribe`", "WAV in, text out"],
        ["`POST /api/apps/{name}/speak`", "`{text}` in, WAV out"],
        ["`GET /api/apps/{name}/files/{path:path}`", "A file an agent wrote in its sandbox"],
        ["`GET /api/apps/{name}/vault`", "The vault's library"],
        ["`POST /api/apps/{name}/vault`", "File documents into the vault"],
        ["`GET /api/apps/{name}/vault/search`", "Search the vault"],
        ["`GET /api/apps/{name}/vault/upcoming`", "Deadlines coming up"],
        ["`GET /api/apps/{name}/vault/{doc_id}`", "One filed document"],
        ["`DELETE /api/apps/{name}/vault/{doc_id}`", "Remove a filed document"],
        ["`GET /api/settings`", "Current settings and choices"],
        ["`PUT /api/settings`", "Change settings (applied at once)"],
        ["`GET /api/realtime`", "Can live captions start, and why not"],
        ["`WS /api/realtime`", "Live captions: 16 kHz audio in, words out"],
        ["`GET /api/wake`", "Is the wake word available"],
        ["`WS /api/wake`", "Wake word detection"],
        ["`GET /api/cutout`", "Is cut-out available"],
        ["`POST /api/cutout`", "Remove a picture's background"],
        ["`GET /api/faces`", "Is face blur available"],
        ["`POST /api/faces`", "Blur the faces in a picture"],
        ["`GET /api/edit`", "Is picture editing available, and which model"],
        ["`POST /api/edit`", "`{image, prompt}`: the edited picture"],
        ["`GET /api/perf`", "Performance page data"],
        ["`GET /api/perf/live`", "Lemonade's live counters"],
        ["`POST /api/perf/bench`", "Run one prompt on several models"],
        ["`GET /api/bench`", "Benchmark tasks and models"],
        ["`POST /api/bench/warm`", "Load a model before timing it"],
        ["`POST /api/bench/task`", "Run one task on one model"],
        ["`GET /api/bench/results`", "Saved results"],
        ["`DELETE /api/bench/results`", "Clear results"],
        ["`GET /api/router`", "The router's routes and status"],
        ["`POST /api/router/register`", "Register `user.Kit-Router` in Lemonade"],
        ["`POST /api/router/explain`", "Which rule and model a prompt would get"],
        ["`POST /api/router/keywords`", "The words that pulled the route, each with a 0–1 score"],
        ["`GET /api/models`", "Models Lemonade has downloaded"],
        ["`POST /api/playground`", "Run the playground's A/B"],
        ["`GET /api/playground/log`", "Recent playground runs"],
        ["`GET /api/homebase/tools`", "Every Hand Picked tool by group (the tool wall)"],
        ["`GET /api/homebase/feed`", "Newest Hand Picked action cards from the inbox feed"],
        ["`GET /api/homebase/trust`", "Classifier calibration and approval policy by item type"],
        ["`POST /api/homebase/feed/{card_id}/actions/{index}`", "Review or run an action from an inbox card"],
        ["`GET /api/homebase/demo`", "The Hand Picked demo reel's prompts (`apps/homebase/demo.yaml`)"],
        ["`GET /api/homebase/recording`", "The recorded every-tool demo the GAIA routing view replays (`demo-recording.json`)"],
        ["`GET /api/homebase/briefing`", "Hand Picked's briefing for today (`?date=YYYY-MM-DD` for another day)"],
        ["`GET /api/homebase/notifications`", "What the heartbeat noticed, newest first (`?include_acked=true` for seen ones too)"],
        ["`POST /api/homebase/notifications/{notification_id}/ack`", "Mark a Hand Picked notification as seen"],
        ["`POST /api/homebase/check`", "Run Hand Picked's heartbeat check now; returns the new notifications"],
        ["`GET /api/homebase/approvals`", "Actions Hand Picked prepared that wait for your yes or no"],
        ["`POST /api/homebase/approvals/{approval_id}`", "Approve or reject one (`{\"approve\": true}`)"],
        ["`GET /api/homebase/activity`", "What the Hand Picked agent did lately"],
        ["`GET /api/homebase/made`", "Files Hand Picked wrote for you (`sandbox/outbox`, `sandbox/out`)"],
        ["`GET /api/homebase/made/{path:path}`", "One of those files, shown or downloaded"],
        ["`POST /api/homebase/inbox`", "Upload photos or files into Hand Picked's inbox (20 MB each; from a phone in LAN mode)"],
        ["`POST /api/pool/agents`", "Wind: start a background agent (`{\"task\", \"screen\"}`); this computer only, like every `/api/pool` route"],
        ["`GET /api/pool/agents`", "Wind: every agent with its colour, state, tile and pending decisions"],
        ["`GET /api/pool/agents/{agent_id}`", "Wind: one agent"],
        ["`DELETE /api/pool/agents/{agent_id}`", "Wind: stop an agent and reject what it waits for"],
        ["`POST /api/pool/agents/{agent_id}/messages`", "Wind: a message from you (`{\"text\", \"kind\": \"instruction\" | \"context\"}`)"],
        ["`POST /api/pool/agents/{agent_id}/decisions`", "Wind: F1/F2/F3 on one approval (`{\"approval_id\", \"choice\": \"confirm\" | \"abort\" | \"edit\"}`); a second decision is refused"],
        ["`GET /api/pool/agents/{agent_id}/frame.jpg`", "Wind: the agent's live view (404 until it has one)"],
        ["`POST /api/pool/focus`", "Wind: the agent under the pointer (`{\"agent_id\"}` or null)"],
        ["`GET /api/pool/events`", "Wind: server-sent events, every agent's state now and then each change"],
      ],
    },
    {
      id: "own-app", kind: "table", title: "Your own app", intro: "`cp -r apps/_template apps/my-app`, edit two files, run `python -m kit --app my-app`. The `app.yaml` keys:",
      head: ["Key", "Meaning"],
      rows: [
        ["`title`, `description`", "Shown in the app picker and as the heading"],
        ["`entry`", "The app type: chat, docs, vision, voice, agent, imagegen, grounded, vault, data"],
        ["`ui`", "The input widget: text, docs, image, audio, vault, table"],
        ["`prompts/*.md`", "One prompt per file, `{{input}}` is what the user typed; `_name.md` are internal steps"],
        ["`prompts/<name>.schema.json`", "Hold a vision or voice answer to a JSON schema"],
        ["`models:`", "Override single roles, e.g. `chat: Qwen3-4B-Instruct-2507-GGUF`"],
        ["`toolbox:`", "`all` (default), `none`, or a list of tools"],
        ["`hands_free`, `voice`, `speakers`", "Send after dictation and read aloud; kokoro voice; split by speaker"],
        ["`agent_backend`, `max_steps`", "Agent: auto, gaia or openai; model turns before it stops"],
        ["`image_size`", "imagegen: output size"],
        ["`grounding`, `cag_max_tokens`, `top_k`, `knowledge`", "grounded: cag, rag or auto; size limit for cag; sections per question; reference folder"],
        ["`tools.py` with `TOOLS = [...]`", "Agent apps: typed, documented functions become tools"],
      ],
    },
  ];

  // ---------- Lemonade ----------
  const FLOW = [
    ["Your browser", "The kit's page (`web/`), on this machine or a phone."],
    ["The kit", "FastAPI on `127.0.0.1:8000`. `kit/llm.py` is the only file that talks to models."],
    ["Lemonade server", "`http://localhost:13305/api/v1`, OpenAI-compatible. Picks, loads and routes models.", true],
    ["A backend process", "One per loaded model: `llama-server`, `whisper`, `kokoro`, `sd-server`, …"],
    ["The device", "GPU (Metal, Vulkan, ROCm), the Ryzen AI NPU, or the CPU."],
  ];
  const IDEAS = [
    ["One local, OpenAI-compatible server", "Any OpenAI client works with `base_url` set to `http://localhost:13305/api/v1`. The kit talks to nothing else; there are no cloud model APIs."],
    ["A model is a catalog entry", "A name (`Qwen3-4B-Instruct-2507-GGUF`) with a recipe, one or more checkpoints (files on Hugging Face) and labels: `chat`, `vision`, `tool-calling`, `reasoning`, `embeddings`, `reranking`, `transcription`, `realtime-transcription`, `tts`, `image`."],
    ["A recipe is the engine", "`llamacpp` (GGUF chat, vision, embeddings, rerankers), `ryzenai-llm` and `flm` (Ryzen AI NPU), `whispercpp` (speech to text), `moonshine` (streaming captions), `kokoro` (speech), `sd-cpp` (pictures and edits), plus `collection.router` and `collection.omni`."],
    ["A backend is the recipe on a device", "`llamacpp` runs on `metal` (Mac), `vulkan` or `rocm` (AMD Radeon), `cuda` or `cpu`; `whispercpp` also on the `npu`. `lemonade backends` shows what is installed; setup installs what the profile needs, otherwise the first use downloads it."],
    ["Loading and swapping", "The first request loads a model (about 1-40 s). One model per type stays loaded (`Max Models/Type 1` in `lemonade status`), so switching chat to vision swaps them. Types: llm, embedding, reranking, transcription, tts, image."],
    ["Memory decides what you see", "Lemonade hides models too big for this machine. On a Mac the GPU may use about two thirds of the RAM (`vram_gb` 11.8 of 16 GB here), so a model must stay under ~10.5 GB. Bigger: a 2-3 bit quantization or a mixture-of-experts model."],
    ["Downloads happen once", "`lemonade pull <model>` downloads into Lemonade's model hub. A listed but missing model downloads on its first request: that's why setup pulls everything before the event."],
    ["Custom models", "`lemonade pull user.NAME --recipe llamacpp --checkpoint main org/repo:file.gguf --label chat` registers any GGUF. It is listed without `user.`. The kit's profiles do this under `custom:`."],
    ["KV cache", "llama.cpp reuses an identical prompt prefix, so a fixed system prompt or a whole reference (first-aid's CAG) costs almost nothing after the first question. ⚡ Performance shows the cached share."],
    ["Context size", "`ctx_size -1` means automatic. Too small for a long prompt: `lemonade load <model> --ctx-size 16384 --save-options`."],
    ["Live transcription", "A WebSocket on a separate port (`websocket_port` in `/health`, auto). The kit relays it as `/api/realtime`."],
    ["Configuration", "`lemonade config` shows every key, `lemonade config set llamacpp.backend=vulkan` changes one. Useful keys: `max_loaded_models`, `ctx_size`, `llamacpp.backend`, `port`."],
  ];
  const CLI = [
    ["`lemonade status`", "Is the server up; version, WebSocket port, models per type, every loaded model with device and context"],
    ["`lemonade list --downloaded`", "Models on disk (without `--downloaded`: everything this machine may run)"],
    ["`lemonade pull <model>`", "Download a model before you need it"],
    ["`lemonade pull user.X --recipe R --checkpoint main org/repo:file --label chat`", "Register and download a custom model"],
    ["`lemonade delete <model>`", "Remove a model from disk"],
    ["`lemonade load <model> --ctx-size N --save-options`", "Load now (warm up), with a bigger context, remembered for later loads"],
    ["`lemonade load <model> --pinned`, `lemonade pin`/`unpin`", "Keep a model loaded so nothing evicts it"],
    ["`lemonade unload [model]`", "Free memory (all models without a name)"],
    ["`lemonade backends [--all]`", "Recipes and backends: installed, installable, unsupported here"],
    ["`lemonade backends install llamacpp:vulkan`", "Install a backend now instead of on first use"],
    ["`lemonade config`, `lemonade config set k=v`", "Show or change the server configuration"],
    ["`lemonade chat [model]`", "Chat in the terminal (`--system` sets a system prompt)"],
    ["`lemonade run <model>`", "Load a model and open Lemonade's own web app"],
    ["`lemonade bench [models]`", "Lemonade's own speed benchmark (`--ctx-size`, `--backend`, `--runs`)"],
    ["`lemonade logs`", "Open the server logs in the web UI"],
    ["`lemonade check-updates`, `cleanup-cache`", "Updates for downloaded models; delete orphaned download files"],
    ["`--host`, `--port`, `--api-key`", "Global options (env `LEMONADE_HOST`, `LEMONADE_PORT`, `LEMONADE_API_KEY`)"],
  ];
  const REST = [
    ["`GET /health`", "Loaded models (type, device, backend, busy), `websocket_port`", "smoke, ⚡ chip, edit"],
    ["`GET /models`", "Downloaded models with labels and size; `?show_all=true`: the whole catalog", "settings, pickers"],
    ["`POST /chat/completions`", "Chat, vision (image in the message), tools, JSON schema", "every chat answer"],
    ["`POST /embeddings`", "Vectors for document search", "docs, vault, grounded"],
    ["`POST /reranking`", "Order passages by relevance to a question", "docs, vault, grounded"],
    ["`POST /audio/transcriptions`", "WAV in, text out (Whisper)", "🎙, voice apps"],
    ["`POST /audio/speech`", "Text in, WAV out (kokoro)", "🔊, voice apps"],
    ["`POST /images/generations`", "A picture from a description", "imagegen, make_image"],
    ["`POST /images/edits`", "A picture changed as told (multipart)", "✏️ Edit"],
    ["`POST /load`, `POST /unload`", "`{model_name}`: load or free a model", "bench warm-up, edit"],
    ["`POST /pull`", "`{model_name}` (custom: `recipe`, `checkpoints`): download", "Windows setup without the CLI"],
    ["`POST /models/register`", "Register a definition, e.g. the router collection", "router"],
    ["`GET /stats`", "Last request's speed, first token, cached tokens; totals", "⚡ Performance"],
    ["`GET /system-info`", "Processor, memory, devices (NPU, GPU, CPU) and backends", "⚡ chip, Performance"],
    ["`ws://<host>:<websocket_port>/realtime?model=`", "Streaming transcription (OpenAI realtime protocol)", "live captions"],
  ];
  const MODELS = [
    ["Qwen3-4B-Instruct-2507 (default chat)", "2.5 GB", "34 tok/s", "Fast everyday answers and tool calls"],
    ["LFM2.5 8B-A1B (MoE)", "4.9 GB", "54 tok/s", "Fastest; thinks first"],
    ["Qwen3-VL 8B", "6.2 GB", "19 tok/s", "Reads photos better than the 4B vision model"],
    ["Qwen3.5 9B", "6.9 GB", "17 tok/s", "Chat and vision in one"],
    ["Gemma 4 12B", "7.3 GB", "13 tok/s", "Chat, vision, tool calls"],
    ["Qwen3 14B", "8.5 GB", "11 tok/s", "Careful reasoning"],
    ["LFM2.5 24B-A2B (MoE)", "8.5 GB", "54 tok/s", "Big-model quality at small-model speed; thinks first"],
    ["Gemma 4 26B-A4B (MoE)", "9.9 GB", "32 tok/s", "Strong, thinks first"],
    ["Qwen3 30B-A3B-2507 (MoE)", "10.3 GB", "41 tok/s", "Best quality that still fits; answers directly"],
  ];
  const TROUBLE = [
    ["Red banner, 503 \"Lemonade is not reachable\"", "Start Lemonade. Mac: it runs as a service, `lemonade status`; Windows: Start menu → Lemonade Server."],
    ["503 \"Model 'X' is not available\"", "`lemonade pull X`, or re-run the setup script."],
    ["A model downloads on first use", "It was listed but not pulled. Pull it before the event; after editing a profile, `lemonade pull <model>`."],
    ["\"Compute error\" while loading", "The model is bigger than the GPU may use (~10.5 GB on a 16 GB Mac). Pick a smaller quantization or a MoE model."],
    ["A model isn't in the list", "Lemonade hides models too big for this machine. Register a smaller quantization as a `custom:` model."],
    ["Everything got slow", "Two big models share memory and the Mac swaps. Use one big model at a time; `lemonade unload` frees memory."],
    ["First answer takes 10-30 s", "The model is loading. Warm up before a demo (ask once, or 🏁 Benchmark → warm)."],
    ["\"request exceeds the available context size\"", "`lemonade load <model> --ctx-size 16384 --save-options`"],
    ["Voice: \"Send WAV audio\"", "Lemonade's Whisper takes WAV only: `ffmpeg -i in.m4a -ar 16000 -ac 1 out.wav`."],
    ["Mic button does nothing", "Open `http://127.0.0.1:8000` or `localhost` (or `--lan` https on a phone) and allow the mic."],
    ["The agent claims it did something it didn't", "Check its steps list (the real tool calls); tighten the prompt or raise `max_steps`."],
    ["`smoke` FAIL on one role", "The line names the model and the fix; other roles still work."],
  ];
  const DAY = [
    "`lemonade status`: the server is up.",
    "`git pull` and `bash scripts/worktree-setup.sh` in each checkout; `.venv/bin/python -m kit.smoke`: every line PASS.",
    "Start the kit: `.venv/bin/python -m kit` (phones: `--lan`). The 🔒 Offline chip should be on; nothing downloads during the event.",
    "Warm up the models you'll demo: ask each app once, or 🏁 Benchmark → warm.",
    "Pick models in ⚙ Settings: the 4B default for speed, Qwen3 30B-A3B when quality matters (one big model at a time).",
    "Team flow: the board, issues, one branch per issue (`docs/hackathon-day.md`). Demo script: `docs/demo.md`.",
  ];

  // ---------- rendering ----------
  const h = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v;
      else if (v != null && v !== false) n.setAttribute(k, v);
    }
    for (const c of kids.flat()) if (c != null && c !== "") n.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return n;
  };
  // `text` → <code>text</code>; everything else stays text (never HTML).
  const rich = (s) => String(s ?? "").split("`").map((part, i) => (i % 2 ? h("code", {}, part) : part));
  let profile = "mac";

  function modelsFor(roles) {
    return h("div", { class: "models" }, roles.map((r) => {
      const optional = r.endsWith("?");
      const key = r.replace("?", "").split(" ")[0];
      const note = r.replace("?", "").slice(key.length).trim();
      const model = PROFILES[profile].models[key];
      return h("span", { "data-role": r },
        h("span", { class: "role" }, (ROLE_NAMES[key] || key) + (optional ? " (optional)" : "")),
        model ? h("code", {}, model) : h("span", { class: "muted" }, ROLE_NAMES[key] ? "not in this profile" : ""),
        note ? h("span", { class: "muted" }, note) : null);
    }));
  }

  function card(item) {
    const rows = [];
    const add = (label, value) => value && rows.push(h("dt", {}, label), h("dd", {}, value));
    add("How", item.how && rich(item.how));
    add("Models", item.roles && modelsFor(item.roles));
    add("API", item.api && rich(item.api));
    add("Files", item.files && rich(item.files));
    add("Setup", item.setup && rich(item.setup));
    add("Good to know", item.more && rich(item.more));
    const d = h("details", { class: "item" },
      h("summary", {}, h("span", { class: "ico", "aria-hidden": "true" }, item.icon),
        h("span", {}, h("span", { class: "name" }, item.name), h("span", { class: "line" }, rich(item.line)))),
      h("div", { class: "body" }, h("dl", {}, rows)));
    d.dataset.search = [item.name, item.line, item.how, item.api, item.files, item.setup, item.more, (item.roles || []).join(" ")]
      .join(" ").toLowerCase();
    return d;
  }

  function table(head, rows) {
    return h("div", { class: "table-wrap" }, h("table", { class: "sheet" },
      h("thead", {}, h("tr", {}, head.map((c) => h("th", { scope: "col" }, c)))),
      h("tbody", {}, rows.map((r) => {
        const tr = h("tr", {}, r.map((c) => h("td", {}, rich(c))));
        tr.dataset.search = r.join(" ").toLowerCase();
        return tr;
      }))));
  }

  function section(id, title, intro, ...content) {
    return h("section", { id, class: "group", "aria-labelledby": id + "-h" },
      h("h2", { id: id + "-h" }, title), intro ? h("p", { class: "muted" }, rich(intro)) : null, content);
  }

  function render() {
    const root = document.getElementById("sheets");
    root.replaceChildren();
    for (const g of GROUPS) {
      root.append(g.kind === "table"
        ? section(g.id, g.title, g.intro, table(g.head, g.rows))
        : section(g.id, g.title, g.intro, h("div", { class: "grid" }, g.items.map(card))));
    }
    const flow = h("div", { class: "flow", role: "list" }, FLOW.map(([t, s, main]) =>
      h("div", { class: main ? "step main" : "step", role: "listitem" }, h("b", {}, t), rich(s))));
    const ideas = h("div", { class: "ideas" }, IDEAS.map(([t, s]) => {
      const d = h("div", {}, h("b", {}, t), h("p", { class: "muted" }, rich(s)));
      d.dataset.search = (t + " " + s).toLowerCase();
      return d;
    }));
    root.append(
      section("lemonade", "How Lemonade works", "Lemonade is AMD's local model server. The kit sends every model call to it; it picks the engine, loads the model onto the GPU, NPU or CPU, and answers in the OpenAI format.", flow, ideas),
      section("lemonade-cli", "Lemonade CLI", "From any terminal. `lemonade --help` lists everything.", table(["Command", "What it does"], CLI)),
      section("lemonade-api", "Lemonade API", "Under `http://localhost:13305/api/v1`. The kit calls these through `kit/llm.py`.", table(["Endpoint", "What it does", "Used by"], REST)),
      section("models", "Which model", "Chat models downloaded with `setup-mac.sh --big`, measured warm on a MacBook Air M4 (16 GB). MoE: mixture of experts, only 1-4B parameters work per token. Change them in ⚙ Settings.", table(["Model", "Size", "Speed", "Use it for"], MODELS)),
      section("trouble", "Troubleshooting", "", table(["You see", "Fix"], TROUBLE)),
      section("day", "On the day", "", h("ol", { class: "checklist" }, DAY.map((s) => {
        const li = h("li", {}, rich(s));
        li.dataset.search = s.toLowerCase();
        return li;
      }))),
    );
    applyFilter();
  }

  // ---------- filter, profile, open all ----------
  const filterBox = document.getElementById("filter");
  function applyFilter() {
    const q = filterBox.value.trim().toLowerCase();
    const words = q.split(/\s+/).filter(Boolean);
    let shown = 0;
    let total = 0;
    const matches = [];
    for (const el of document.querySelectorAll("#sheets [data-search]")) {
      total++;
      const hit = words.every((w) => el.dataset.search.includes(w));
      el.classList.toggle("hidden-by-filter", !hit);
      if (hit) { shown++; matches.push(el); }
    }
    for (const sec of document.querySelectorAll("#sheets section.group")) {
      const any = !sec.querySelector("[data-search]") || sec.querySelector("[data-search]:not(.hidden-by-filter)");
      sec.classList.toggle("hidden-by-filter", Boolean(words.length) && !any);
    }
    // A short list of hits is easier to read open.
    if (words.length && matches.length <= 6) matches.forEach((el) => { if (el.tagName === "DETAILS") el.open = true; });
    document.getElementById("count").textContent = words.length ? `${shown} of ${total}` : `${total} entries`;
    document.getElementById("none").hidden = !words.length || shown > 0;
  }
  filterBox.addEventListener("input", applyFilter);

  const pick = document.getElementById("profile");
  for (const [id, p] of Object.entries(PROFILES)) pick.append(h("option", { value: id }, id));
  pick.addEventListener("change", () => { profile = pick.value; refreshModels(); });
  function refreshModels() {
    for (const span of document.querySelectorAll(".models")) {
      const roles = [...span.children].map((c) => c.dataset.role);
      span.replaceWith(modelsFor(roles));
    }
    pick.title = PROFILES[profile].title;
  }

  const expand = document.getElementById("expand");
  expand.addEventListener("click", () => {
    const open = expand.textContent === "Open all";
    document.querySelectorAll("#sheets details.item:not(.hidden-by-filter)").forEach((d) => { d.open = open; });
    expand.textContent = open ? "Close all" : "Open all";
  });

  // ---------- this machine (live from the kit, if it answers) ----------
  async function machine() {
    const line = document.getElementById("machine-line");
    const roles = document.getElementById("machine-roles");
    try {
      const [health, hw] = await Promise.all([
        fetch("/api/health").then((r) => r.json()),
        fetch("/api/hardware").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      ]);
      if (PROFILES[health.profile]) { profile = health.profile; pick.value = profile; refreshModels(); }
      const devices = (hw?.devices || []).filter((d) => d.available).map((d) => d.label).join(", ");
      line.replaceChildren(...rich(
        `Profile \`${health.profile}\`${hw ? ` on ${hw.processor} (${hw.memory}${devices ? `; ${devices}` : ""})` : ""}. ` +
        (health.lemonade ? `Lemonade answers at \`${health.url}\`` : "Lemonade is not answering: start it, then reload") +
        (health.models_missing?.length ? `; not downloaded: ${health.models_missing.join(", ")}.` : ".") +
        (health.offline?.on ? " 🔒 Offline guard on." : "")));
      roles.replaceChildren(...Object.entries(health.models || {}).map(([role, model]) =>
        h("div", {}, h("dt", {}, ROLE_NAMES[role] || role), h("dd", {}, model))));
    } catch {
      line.textContent = "The kit isn't answering, so this shows the profiles' defaults. Start it with python -m kit.";
    }
  }

  render();
  machine();
})();
