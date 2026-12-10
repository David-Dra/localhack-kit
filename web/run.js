// ▶ Run under answers that contain Python code (```python … ```): the code runs in this browser with Pyodide,
// offline, from web/vendor/pyodide (fetched by setup: scripts/fetch_vendor.py). Nothing runs until you press ▶.
// It runs in a worker (web/run-worker.js) whose CSP keeps it from the kit's API and the internet.
// When the code fails, 🩹 Fix it asks the model again with the error.
"use strict";

const KitRun = (() => {
  const FENCE = /```(?:python3?|py)[ \t]*\r?\n([\s\S]*?)```/gi;
  const TIME_LIMIT_S = 60;
  let worker = null; // kept between runs: Python loads once (a few seconds), each run gets a clean namespace
  let current = null; // { onEvent } of the run in progress
  let available = null;

  function blocks(text) {
    return [...String(text || "").matchAll(FENCE)].map((m) => m[1].replace(/\s+$/, "")).filter(Boolean);
  }

  async function hasPyodide() {
    if (available === null) {
      try {
        available = (await fetch("vendor/pyodide/pyodide-lock.json", { method: "HEAD" })).ok;
      } catch { available = false; }
    }
    return available;
  }

  function startWorker() {
    worker = new Worker("run-worker.js", { type: "module" });
    worker.onmessage = (e) => { if (current && e.data) current.onEvent(e.data); };
    worker.onerror = (e) => {
      if (!current) return;
      current.onEvent({ type: "err", text: `${e.message || "Python could not start"}\n` });
      current.onEvent({ type: "done", ok: false });
    };
  }

  function stop(reason) {
    if (!current) return;
    worker.terminate(); // the next run starts a fresh worker and loads Python again
    worker = null;
    current.onEvent({ type: "err", text: reason });
    current.onEvent({ type: "done", ok: false });
  }

  function run(code, onEvent) {
    stop("Stopped: another ▶ Run started.");
    if (!worker) startWorker();
    return new Promise((resolve) => {
      const timer = setTimeout(() => stop(`Stopped after ${TIME_LIMIT_S} s.`), TIME_LIMIT_S * 1000);
      const me = {
        onEvent: (m) => {
          if (current !== me) return;
          onEvent(m);
          if (m.type === "done") { clearTimeout(timer); current = null; resolve(m.ok); }
        },
      };
      current = me;
      worker.postMessage({ code });
    });
  }

  function panel(code, onFix, label) {
    const out = document.createElement("pre");
    out.className = "run-out";
    out.hidden = true;
    const figs = document.createElement("div");
    figs.className = "run-figures";
    const status = document.createElement("span");
    status.className = "muted hint";
    const runBtn = document.createElement("button");
    runBtn.type = "button";
    runBtn.className = "run-btn";
    runBtn.textContent = "▶ Run";
    runBtn.title = "Run this Python code in your browser (Pyodide, offline, sandboxed: no files, no network)";
    const stopBtn = document.createElement("button");
    stopBtn.type = "button";
    stopBtn.textContent = "⏹ Stop";
    stopBtn.hidden = true;
    const fixBtn = document.createElement("button");
    fixBtn.type = "button";
    fixBtn.textContent = "🩹 Fix it";
    fixBtn.title = "Ask the model to fix the code, with the error";
    fixBtn.hidden = true;
    let errors = "";

    runBtn.addEventListener("click", async () => {
      if (!(await hasPyodide())) {
        out.hidden = false;
        out.textContent = "Python for the browser is not installed yet: run the setup script again "
          + "(or python scripts/fetch_vendor.py pyodide).";
        return;
      }
      out.hidden = false;
      out.replaceChildren();
      figs.replaceChildren();
      errors = "";
      fixBtn.hidden = true;
      runBtn.disabled = true;
      stopBtn.hidden = false;
      const ok = await run(code, (m) => {
        if (m.type === "status") status.textContent = m.text;
        else if (m.type === "out" || m.type === "err") {
          const span = document.createElement("span");
          if (m.type === "err") { span.className = "run-err"; errors += m.text; }
          span.textContent = m.text;
          out.append(span);
        } else if (m.type === "figure") { // a matplotlib figure, PNG drawn in the worker
          figs.append(Object.assign(document.createElement("img"), {
            src: `data:image/png;base64,${m.png}`, alt: `Figure ${figs.children.length + 1} from the code` }));
        }
      });
      runBtn.disabled = false;
      stopBtn.hidden = true;
      status.textContent = ok ? "✓ done" : "✗ failed";
      if (!out.textContent && figs.children.length) out.hidden = true;
      else if (!out.textContent) out.textContent = ok ? "(no output: print() what you want to see)" : "";
      fixBtn.hidden = ok || !onFix;
    });
    stopBtn.addEventListener("click", () => stop("Stopped."));
    fixBtn.addEventListener("click", () => onFix(code, errors.trim().split("\n").slice(-12).join("\n")));

    const bar = document.createElement("div");
    bar.className = "run-bar";
    if (label) {
      const what = document.createElement("span");
      what.className = "muted hint";
      what.textContent = label;
      bar.append(what);
    }
    bar.append(runBtn, stopBtn, fixBtn, status);
    const box = document.createElement("div");
    box.className = "run-panel";
    box.append(bar, out, figs);
    return box;
  }

  // Adds a ▶ Run panel to `container` for each Python block in `text`. onFix(code, error) is optional.
  function attach(container, text, onFix) {
    const found = blocks(text);
    found.forEach((code, i) => {
      const first = code.split("\n").find((l) => l.trim()) || "";
      const label = found.length > 1 ? `Python ${i + 1}/${found.length}: ${first.trim().slice(0, 40)}` : "";
      container.append(panel(code, onFix, label));
    });
    return found.length;
  }

  return { attach, blocks };
})();
