// ▶ Run (web/run.js): Python with Pyodide, in this module worker. The server sends this file with a CSP
// (kit/server.py run_worker_csp) that lets it load and fetch web/vendor/pyodide/ and nothing else, so the code it
// runs cannot call the kit's API or reach the internet. A worker has no page, cookies or storage of the page.
// A loop that never ends is stopped by ending the worker (run.js).
const BASE = new URL("vendor/pyodide/", self.location.href).href;
const MAX_OUT = 20000; // characters of output per run
const MAX_FIGURES = 6;
// A worker has no page to draw on: matplotlib renders to PNG (Agg), and the run's figures are sent to run.js.
const MPL_SETUP = `import os, warnings
os.environ["MPLBACKEND"] = "Agg"
warnings.filterwarnings("ignore", message=".*non-interactive.*")`;
const MPL_FIGURES = `import sys, io, base64
_png = []
if "matplotlib.pyplot" in sys.modules:
    import matplotlib.pyplot as _plt
    for _n in _plt.get_fignums()[:${MAX_FIGURES}]:
        _b = io.BytesIO()
        _plt.figure(_n).savefig(_b, format="png", dpi=100, bbox_inches="tight")
        _png.append(base64.b64encode(_b.getvalue()).decode())
    _plt.close("all")
_png`;

let py = null;
let sent = 0;

function out(type, text) {
  if (sent > MAX_OUT) return;
  sent += text.length;
  postMessage({ type, text: sent > MAX_OUT ? `${text.slice(0, MAX_OUT)}\n(output cut)` : text });
}

// A traceback without Pyodide's own frames: it starts at the user's code ("<exec>").
function userFrames(message) {
  const at = message.indexOf('  File "<exec>"');
  return message.startsWith("Traceback") && at > 0 ? `Traceback (most recent call last):\n${message.slice(at)}` : message;
}

// Say what the sandbox refused (e.g. code that tries to reach the network), instead of a bare "failed to fetch".
self.addEventListener("securitypolicyviolation", (e) => {
  out("err", `blocked by the sandbox: ${e.blockedURI || e.violatedDirective}\n`);
});

function figures() {
  try {
    const found = py.runPython(MPL_FIGURES, { globals: py.globals.get("dict")() });
    for (const png of found.toJs()) postMessage({ type: "figure", png });
    found.destroy();
  } catch (err) {
    out("err", `could not draw the figure: ${err.message || err}\n`);
  }
}

self.onmessage = async (e) => {
  const code = String(e.data && e.data.code);
  sent = 0;
  try {
    if (!py) {
      postMessage({ type: "status", text: "Loading Python (Pyodide)…" });
      const { loadPyodide } = await import(`${BASE}pyodide.mjs`);
      py = await loadPyodide({ indexURL: BASE });
      py.setStdout({ batched: (s) => out("out", `${s}\n`) });
      py.setStderr({ batched: (s) => out("err", `${s}\n`) });
      py.runPython(MPL_SETUP);
    }
    await py.loadPackagesFromImports(code, {
      messageCallback: (m) => postMessage({ type: "status", text: m }),
      errorCallback: (m) => out("err", `${m}\n`),
    });
    postMessage({ type: "status", text: "Running…" });
    const scope = py.globals.get("dict")(); // every run starts clean
    try {
      const value = await py.runPythonAsync(code, { globals: scope });
      if (value !== undefined && value !== null) {
        out("out", `${value}\n`);
        if (typeof value.destroy === "function") value.destroy();
      }
    } finally {
      figures(); // also after an error: a plot drawn before the failing line still shows
      scope.destroy();
    }
    postMessage({ type: "done", ok: true });
  } catch (err) {
    out("err", userFrames(String(err && err.message ? err.message : err)));
    postMessage({ type: "done", ok: false });
  }
};
