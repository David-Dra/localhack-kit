// localhack-kit benchmark page: graded tasks on every local chat model, a leaderboard and a quality-vs-speed chart.
"use strict";

const $ = (sel) => document.querySelector(sel);
const SVG = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  if (!res.ok) throw new Error((body && (body.error || body.detail)) || `HTTP ${res.status}`);
  return body;
}

function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { /* private mode */ }
  return null;
}

// ---------- theme (same key as the other pages) ----------
function applyTheme(t) {
  if (t) document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}
applyTheme(store("lk-theme"));
$("#theme-toggle").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  const next = dark ? "light" : "dark";
  applyTheme(next);
  store("lk-theme", next);
});

// ---------- formatting ----------
const short = (m) => String(m || "").replace(/-GGUF$/, "");
const pct = (v) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const num = (n, d = 1) => (n == null ? "—" : Number(n).toLocaleString(undefined, { maximumFractionDigits: d }));
function ago(ts) {
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (!(s >= 0)) return ts;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts).toLocaleDateString();
}

// ---------- tooltip (hover and keyboard focus show the same details) ----------
const tip = $("#tip");
function showTip(target, lines) {
  tip.replaceChildren(...lines.map((l, i) => el(i ? "div" : "strong", {}, l)));
  tip.hidden = false;
  const r = target.getBoundingClientRect();
  const w = tip.offsetWidth;
  const h = tip.offsetHeight;
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2))}px`;
  tip.style.top = `${r.top - h - 8 < 8 ? r.bottom + 8 : r.top - h - 8}px`;
}
const hideTip = () => { tip.hidden = true; };
window.addEventListener("scroll", hideTip, { passive: true });

// ---------- state ----------
let page = null; // GET /api/bench
let running = false;
let stopAsked = false;
const sizeOf = (id) => { const m = page.models.find((x) => x.id === id); return m ? m.size_gb : null; };

function meter(value, big = false) {
  return el("div", { class: `meter${big ? " big" : ""}` },
    el("span", { class: "v" }, pct(value)),
    el("span", { class: "track", "aria-hidden": "true" },
      el("span", { class: "fill", style: `width:${Math.round((value || 0) * 100)}%` })));
}

// ---------- leaderboard ----------
const open = new Set();
function renderBoard() {
  const rows = page.rows || [];
  const cats = Object.entries(page.categories);
  if (!rows.length) {
    $("#board").replaceChildren(el("p", { class: "empty" }, "No results yet. Tick models below and press Run the benchmark."));
    $("#board-note").textContent = "";
    return;
  }
  const head = el("tr", {},
    el("th", { class: "rank", scope: "col" }, "#"),
    el("th", { scope: "col" }, "Model"),
    el("th", { scope: "col" }, "Score"),
    ...cats.map(([, title]) => el("th", { scope: "col" }, title)),
    el("th", { class: "num", scope: "col", title: "Median generation speed over the tasks" }, "tok/s"),
    el("th", { class: "num", scope: "col", title: "Median time to the first token" }, "First token"),
    el("th", { class: "num", scope: "col", title: "Time to load the model before the tasks" }, "Load"),
    el("th", { class: "num", scope: "col" }, "Size"));
  const body = [];
  rows.forEach((r, i) => {
    const size = sizeOf(r.model);
    const partial = r.tasks < page.total_tasks;
    const btn = el("button", { type: "button", "aria-expanded": String(open.has(r.model)) }, short(r.model),
      el("span", { class: "sub" }, [r.device && r.backend ? `${r.device} · ${r.backend}` : null,
        partial ? `${r.tasks} of ${page.total_tasks} tasks` : null, ago(r.measured)].filter(Boolean).join(" · ")));
    btn.addEventListener("click", () => {
      if (open.has(r.model)) open.delete(r.model); else open.add(r.model);
      renderBoard();
    });
    body.push(el("tr", {},
      el("td", { class: "rank" }, String(i + 1)),
      el("td", { class: "model" }, btn),
      el("td", {}, meter(r.overall, true)),
      ...cats.map(([c]) => el("td", {}, r.categories[c] == null ? "—" : meter(r.categories[c]))),
      el("td", { class: "num" }, num(r.tokens_per_s)),
      el("td", { class: "num" }, r.ttft_s == null ? "—" : `${num(r.ttft_s, 2)} s`),
      el("td", { class: "num" }, r.load_s == null ? "—" : `${num(r.load_s)} s`),
      el("td", { class: "num" }, size == null ? "—" : `${num(size)} GB`)));
    if (open.has(r.model)) {
      body.push(el("tr", { class: "detail" }, el("td", {}), el("td", { colspan: String(cats.length + 6) },
        el("ul", { class: "task-list" }, r.results.map((t) => el("li", {},
          el("span", { class: `score${t.score === 0 ? " zero" : ""}` }, pct(t.score)),
          el("span", {}, el("code", {}, t.task), " · ", t.why,
            t.reply ? el("span", { class: "reply" }, ` → ${t.reply.length > 180 ? `${t.reply.slice(0, 180)}…` : t.reply}`) : null)))))));
    }
  });
  $("#board").replaceChildren(el("div", { class: "table-wrap" },
    el("table", { class: "board" }, el("thead", {}, head), el("tbody", {}, body))));
  $("#board-note").textContent = `${rows.length} model${rows.length === 1 ? "" : "s"} · ${page.total_tasks} tasks`;
}

// ---------- quality vs speed ----------
function frontier(points) {
  // Pareto: no other point is both faster and better (ties count as not better).
  return points.filter((p) => !points.some((q) => q !== p && q.x >= p.x && q.y >= p.y && (q.x > p.x || q.y > p.y)));
}

function renderScatter() {
  const pts = (page.rows || []).filter((r) => r.overall != null && r.tokens_per_s != null)
    .map((r) => ({ r, x: r.tokens_per_s, y: r.overall }));
  if (pts.length < 2) {
    $("#scatter").replaceChildren(el("p", { class: "empty" }, "Benchmark at least two models to see them side by side."));
    return;
  }
  const W = 640; const H = 310; const m = { l: 44, r: 16, t: 28, b: 38 };
  const xmax = Math.ceil(Math.max(...pts.map((p) => p.x)) / 10) * 10 || 10;
  const sx = (v) => m.l + (v / xmax) * (W - m.l - m.r);
  const sy = (v) => H - m.b - v * (H - m.t - m.b);
  const front = new Set(frontier(pts));
  const grid = svg("g", { class: "grid" });
  const axis = svg("g", { class: "axis" });
  for (let v = 0; v <= 1.0001; v += 0.25) {
    grid.append(svg("line", { x1: m.l, x2: W - m.r, y1: sy(v), y2: sy(v) }));
    axis.append(svg("text", { x: m.l - 6, y: sy(v) + 4, "text-anchor": "end" }, `${Math.round(v * 100)}%`));
  }
  const step = xmax <= 20 ? 5 : xmax <= 60 ? 10 : 20;
  for (let v = 0; v <= xmax; v += step) {
    axis.append(svg("text", { x: sx(v), y: H - m.b + 16, "text-anchor": "middle" }, String(v)));
  }
  axis.append(svg("text", { class: "axis-title", x: (m.l + W - m.r) / 2, y: H - 4, "text-anchor": "middle" }, "tokens per second →"));
  axis.append(svg("text", { class: "axis-title", x: m.l - 6, y: 10, "text-anchor": "end" }, "score ↑"));
  const line = [...front].sort((a, b) => a.x - b.x);
  const frontLine = line.length > 1
    ? svg("polyline", { class: "frontier-line", points: line.map((p) => `${sx(p.x)},${sy(p.y)}`).join(" ") }) : null;
  const dots = svg("g");
  const labels = svg("g");
  const hits = svg("g");
  // others first, so frontier dots draw on top
  for (const p of [...pts].sort((a, b) => front.has(a) - front.has(b))) {
    const cx = sx(p.x); const cy = sy(p.y);
    dots.append(svg("circle", { class: `dot ${front.has(p) ? "front" : "other"}`, cx, cy, r: 5 }));
    if (front.has(p)) {
      const right = cx < W - 150;
      labels.append(svg("text", { class: "lbl", x: right ? cx + 9 : cx - 9, y: cy - 11, "text-anchor": right ? "start" : "end" }, short(p.r.model)));
    }
    const size = sizeOf(p.r.model);
    const lines = [short(p.r.model), `score ${pct(p.y)} · ${num(p.x)} tok/s`,
      `first token ${p.r.ttft_s == null ? "—" : `${num(p.r.ttft_s, 2)} s`}${size == null ? "" : ` · ${num(size)} GB`}`,
      front.has(p) ? "best for its speed" : "a model on the line is faster and at least as good"];
    const hit = svg("circle", { class: "hit", cx, cy, r: 12, tabindex: "0", role: "img", "aria-label": lines.join(", ") });
    hit.addEventListener("mouseenter", () => showTip(hit, lines));
    hit.addEventListener("focus", () => showTip(hit, lines));
    hit.addEventListener("mouseleave", hideTip);
    hit.addEventListener("blur", hideTip);
    hits.append(hit);
  }
  const chart = svg("svg", { class: "scatter", viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": "Score against tokens per second, one dot per model" },
    grid, axis, frontLine, dots, labels, hits);
  $("#scatter").replaceChildren(chart,
    el("p", { class: "legend" },
      el("span", {}, el("i", { style: "background:var(--chart)" }), "best for its speed (labeled)"),
      el("span", {}, el("i", { style: "background:var(--muted)" }), "other models (hover for the name)")));
}

// ---------- tasks ----------
function rule(g) {
  const args = (a) => Object.entries(a || {}).map(([k, r]) => `${k} ${r.calc != null ? `= ${r.calc} when calculated`
    : r.number != null ? `= ${r.number}` : r.contains != null ? `contains “${r.contains}”` : `is ${r.one_of.join(" / ")}`}`).join(", ");
  switch (g.kind) {
    case "tool": return `Must call ${g.name}${g.args ? ` with ${args(g.args)}` : ""}.`;
    case "no_tool": return `Must answer without a tool, saying “${g.any[0]}”.`;
    case "number": return `The answer is ${g.value}, and only that number.`;
    case "word": return `The whole reply is “${g.answer}”.`;
    case "json": return g.list ? `JSON array ${JSON.stringify(g.list)}, nothing else.` : `JSON with ${Object.entries(g.fields).map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(", ")}.`;
    case "lines": return `Exactly ${g.count} lines, no bullets or numbers.`;
    case "lipogram": return `No “${g.letter}” anywhere, at least ${g.min_words} words.`;
    case "max_words": return `At most ${g.max} words, keeps the key idea.`;
    default: return g.kind;
  }
}

function renderTasks() {
  const groups = Object.entries(page.categories).map(([c, title]) => {
    const tasks = page.tasks.filter((t) => t.category === c);
    return el("div", {}, el("h3", {}, `${title} (${tasks.length})`),
      el("ol", {}, tasks.map((t) => el("li", {}, t.tools ? "🛠 " : "", t.input, el("span", { class: "rule" }, rule(t.grade))))));
  });
  $("#tasks").replaceChildren(...groups);
}

// ---------- pickers ----------
function renderPicks() {
  const saved = (() => { try { return JSON.parse(store("lk-bench-models") || "null"); } catch { return null; } })();
  const want = new Set(saved || page.models.filter((m) => m.default).map((m) => m.id));
  $("#model-picks").replaceChildren(...page.models.map((m) => {
    const box = el("input", { type: "checkbox", value: m.id });
    box.checked = want.has(m.id);
    box.addEventListener("change", saveModels);
    return el("label", { title: (m.labels || []).join(", ") }, box, short(m.id),
      el("span", { class: "size" }, m.size_gb == null ? "" : `${num(m.size_gb)} GB`),
      m.tool_calling ? null : el("span", { class: "size", title: "Lemonade doesn't label this model for tool calling" }, "· no tool label"));
  }));
  $("#cat-picks").replaceChildren(...Object.entries(page.categories).map(([c, title]) => {
    const box = el("input", { type: "checkbox", value: c });
    box.checked = true;
    return el("label", {}, box, title);
  }));
}
function saveModels() { store("lk-bench-models", JSON.stringify(picked("#model-picks"))); }
const picked = (sel) => [...document.querySelectorAll(`${sel} input:checked`)].map((b) => b.value);
function setPicks(fn) {
  document.querySelectorAll("#model-picks input").forEach((b) => { b.checked = fn(page.models.find((m) => m.id === b.value)); });
  saveModels();
}
$("#pick-default").addEventListener("click", () => setPicks((m) => m.default));
$("#pick-all").addEventListener("click", () => setPicks(() => true));
$("#pick-none").addEventListener("click", () => setPicks(() => false));

// ---------- running ----------
function status(text, cls = "") { const s = $("#status"); s.className = `status ${cls}`; s.textContent = text; }
function progress(done, total) {
  const bar = $("#progress");
  bar.hidden = false;
  const p = total ? Math.round((done / total) * 100) : 0;
  bar.setAttribute("aria-valuenow", String(p));
  bar.firstElementChild.style.width = `${p}%`;
}

async function refresh() {
  const r = await api("/api/bench/results");
  page.rows = r.rows;
  page.total_tasks = r.total_tasks;
  renderBoard();
  renderScatter();
}

async function runBench() {
  const models = picked("#model-picks");
  const cats = new Set(picked("#cat-picks"));
  const tasks = page.tasks.filter((t) => cats.has(t.category));
  if (!models.length || !tasks.length) { status("Tick at least one model and one category.", "bad"); return; }
  running = true; stopAsked = false;
  $("#run").disabled = true; $("#stop").hidden = false;
  const total = models.length * (tasks.length + 1);
  let done = 0; let run = null;
  try {
    for (const [mi, model] of models.entries()) {
      if (stopAsked) break;
      status(`${short(model)} (${mi + 1}/${models.length}): loading…`);
      const w = await api("/api/bench/warm", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model, run }) });
      run = w.run;
      progress(++done, total);
      let sum = 0;
      for (const [ti, t] of tasks.entries()) {
        if (stopAsked) break;
        status(`${short(model)} (${mi + 1}/${models.length}): ${t.id} (${ti + 1}/${tasks.length})`);
        const r = await api("/api/bench/task", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model, task: t.id, run }) });
        sum += r.score;
        progress(++done, total);
      }
      await refresh();
      status(`${short(model)}: ${Math.round((sum / tasks.length) * 100)}% of the points in this run`);
    }
    status(stopAsked ? "Stopped. The results so far are saved." : `Done: ${models.length} model${models.length === 1 ? "" : "s"}, ${tasks.length} tasks each.`, "ok");
  } catch (e) {
    status(`✕ ${e.message}`, "bad");
  } finally {
    running = false;
    $("#run").disabled = false; $("#stop").hidden = true;
    refresh().catch(() => {});
  }
}
$("#run").addEventListener("click", runBench);
$("#stop").addEventListener("click", () => { stopAsked = true; status("Stopping after this task…"); });
window.addEventListener("beforeunload", (e) => { if (running) e.preventDefault(); });

// ---------- export / clear ----------
$("#export-csv").addEventListener("click", () => {
  const cats = Object.keys(page.categories);
  const head = ["rank", "model", "score", ...cats, "tokens_per_s", "first_token_s", "load_s", "size_gb", "tasks", "device", "backend", "measured"];
  const q = (v) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  const lines = [head.join(","), ...(page.rows || []).map((r, i) => [i + 1, r.model, r.overall, ...cats.map((c) => r.categories[c]),
    r.tokens_per_s, r.ttft_s, r.load_s, sizeOf(r.model), r.tasks, r.device, r.backend, r.measured].map(q).join(","))];
  const a = el("a", { href: URL.createObjectURL(new Blob([`${lines.join("\n")}\n`], { type: "text/csv" })), download: "localhack-benchmark.csv" });
  document.body.append(a); a.click(); a.remove();
});
$("#clear").addEventListener("click", async () => {
  if (!confirm("Delete every saved benchmark result on this machine?")) return;
  await api("/api/bench/results", { method: "DELETE" }).catch((e) => status(`✕ ${e.message}`, "bad"));
  open.clear();
  refresh();
});

// ---------- start ----------
(async () => {
  try {
    page = await api("/api/bench");
  } catch (e) {
    $("#banner").textContent = `The kit server is not answering (${e.message}). Is \`python -m kit\` running?`;
    $("#banner").hidden = false;
    return;
  }
  if (page.error) {
    $("#banner").textContent = `Lemonade is not reachable, so no models to run: ${page.error}`;
    $("#banner").hidden = false;
  }
  renderBoard();
  renderScatter();
  renderPicks();
  renderTasks();
})();
