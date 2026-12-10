// localhack-kit performance page: Lemonade's counters (polled), a same-prompt model comparison, and the runtimes.
"use strict";

const $ = (sel) => document.querySelector(sel);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  if (!res.ok) throw new Error((body && body.error) || `HTTP ${res.status}`);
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
const fmt = (n, digits = 1) => (n == null ? "—" : Number(n).toLocaleString(undefined, { maximumFractionDigits: digits }));
const compact = (n) => (n == null ? "—" : Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n));
const short = (m) => String(m || "").replace(/-GGUF$/, "");

// ---------- tooltip (hover and keyboard focus show the same details) ----------
const tip = $("#tip");
function showTip(target, lines) {
  tip.replaceChildren(...lines.map((l, i) => el(i ? "div" : "strong", {}, l)));
  tip.hidden = false;
  const r = target.getBoundingClientRect();
  const w = tip.offsetWidth;
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2))}px`;
  tip.style.top = `${r.bottom + 6}px`;
}
const hideTip = () => { tip.hidden = true; };
window.addEventListener("scroll", hideTip, { passive: true }); // the tip is position:fixed, it would float away
function withTip(node, lines) {
  node.setAttribute("tabindex", "0");
  node.addEventListener("mouseenter", () => showTip(node, lines()));
  node.addEventListener("focus", () => showTip(node, lines()));
  node.addEventListener("mouseleave", hideTip);
  node.addEventListener("blur", hideTip);
  return node;
}

// ---------- right now: stat tiles ----------
const history = []; // tok/s of each new request seen while the page is open
let lastRequests = null;

function sparkline(values) {
  if (values.length < 2) return null;
  const w = 120, h = 28, pad = 4;
  const max = Math.max(...values), min = Math.min(...values);
  const x = (i) => pad + (i * (w - 2 * pad)) / (values.length - 1);
  const y = (v) => h - pad - ((v - min) / (max - min || 1)) * (h - 2 * pad);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "spark");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `tok/s of the last ${values.length} requests: ${values.map((v) => fmt(v)).join(", ")}`);
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", values.map((v, i) => `${x(i)},${y(v)}`).join(" "));
  line.setAttribute("vector-effect", "non-scaling-stroke");
  const dot = document.createElementNS(ns, "circle");
  dot.setAttribute("cx", x(values.length - 1));
  dot.setAttribute("cy", y(values[values.length - 1]));
  dot.setAttribute("r", "4");
  svg.append(line, dot);
  return svg;
}

function tile(label, value, unit, sub, extra = null) {
  return el("div", { class: "tile" },
    el("span", { class: "label" }, label),
    el("span", { class: "value" }, value, unit ? el("small", {}, ` ${unit}`) : null),
    sub ? el("span", { class: "sub" }, sub) : null,
    extra);
}

function renderTiles(live) {
  if (!live.lemonade) {
    $("#tiles").replaceChildren(el("p", { class: "muted" }, "Lemonade is not answering, so there are no counters."));
    return;
  }
  const { last, totals, now } = live;
  if (totals.requests != null && totals.requests !== lastRequests) {
    // A 1-token call (the comparison's model load) has no meaningful speed, so it is left out of the line.
    if (lastRequests != null && last.tokens_per_s && (last.output_tokens || 0) >= 8) history.push(last.tokens_per_s);
    if (history.length > 12) history.shift();
    lastRequests = totals.requests;
  }
  const cachePct = totals.cache_share == null ? null : Math.round(totals.cache_share * 100);
  $("#tiles").replaceChildren(
    tile("Generation speed", fmt(last.tokens_per_s), "tok/s",
      history.length > 1 ? `last request · the line: ${history.length} requests since you opened this page` : "last request, generation alone",
      sparkline(history)),
    tile("Time to first token", last.ttft_s == null ? "—" : fmt(last.ttft_s, 2), "s",
      last.cache_tokens ? `last request · ${fmt(last.cache_tokens, 0)} of ${fmt(last.prompt_tokens, 0)} prompt tokens cached` : "last request"),
    tile("Prompt cache reuse", cachePct == null ? "—" : `${cachePct}`, "%",
      totals.prompt_tokens ? `${compact(totals.cache_tokens)} of ${compact(totals.prompt_tokens)} prompt tokens came from Lemonade's KV cache` : "no prompts yet"),
    tile("Requests served", compact(totals.requests), "",
      `${compact(totals.output_tokens)} tokens generated · ${fmt(now.active_requests, 0)} running now`),
    tile("Router decisions", compact(totals.routing_decisions), "",
      totals.routing_decisions ? `${compact(totals.routing_switches)} model switch${totals.routing_switches === 1 ? "" : "es"} · ⚙ Settings → Router` : "pick user.Kit-Router in ⚙ Settings"));
}

// ---------- compare chat models ----------
let models = [];
let results = []; // one per ticked model, in order; null while pending

const DEFAULT_PICKS = 4; // each model loads before it runs, so more than a few makes a long wait

function renderPicks() {
  let ticked = 0;
  $("#model-picks").replaceChildren(...models.map((m) => {
    const tick = !m.startsWith("user.Kit-Router") && ticked++ < DEFAULT_PICKS;
    return el("label", {}, el("input", { type: "checkbox", value: m, ...(tick ? { checked: "" } : {}) }), short(m));
  }));
  if (!models.length) $("#model-picks").append(el("span", { class: "muted" }, "No downloaded chat models found."));
}

function renderBench(order) {
  const done = results.filter(Boolean);
  const max = Math.max(1, ...done.map((r) => r.decode_tokens_per_s || r.tokens_per_s || 0));
  const bars = el("div", { class: "bars bench-bars", role: "img", "aria-label": "Generation speed per model, tokens per second" },
    order.map((m, i) => {
      const r = results[i];
      const speed = r ? (r.decode_tokens_per_s ?? r.tokens_per_s) : null;
      const row = el("div", { class: "bar-row", ...(r === null ? { "data-pending": "" } : {}) },
        el("span", { class: "bar-label" }, short(r ? r.model : m)),
        el("span", { class: "bar-track" }, r ? el("span", { class: "bar-fill", style: `width:${((speed || 0) / max) * 100}%` }) : null),
        el("span", { class: "bar-value" }, r ? `${fmt(speed)} tok/s` : r === null ? "waiting…" : "—"));
      return r ? withTip(row, () => [
        short(r.model) + (r.route ? ` (router: ${r.route.rule})` : ""),
        `${r.device ? `${r.device} · ${r.backend}` : "device unknown"}`,
        `first token ${r.ttft_s == null ? "—" : `${fmt(r.ttft_s, 2)} s`} · load ${fmt(r.load_s, 2)} s`,
        `${fmt(r.output_tokens, 0)} tokens in ${fmt(r.ms / 1000, 1)} s`,
      ]) : row;
    }));
  const table = done.length ? el("div", { class: "table-wrap" }, el("table", {},
    el("thead", {}, el("tr", {}, ["Model", "Runs on", "Load s", "First token s", "tok/s", "Tokens", "Total s"].map((h, i) =>
      el("th", { class: i > 1 ? "num" : "" }, h)))),
    el("tbody", {}, done.map((r) => el("tr", {},
      el("td", {}, short(r.model)), el("td", {}, r.device ? `${r.device} · ${r.backend}` : "—"),
      el("td", { class: "num" }, fmt(r.load_s, 2)), el("td", { class: "num" }, r.ttft_s == null ? "—" : fmt(r.ttft_s, 2)),
      el("td", { class: "num" }, fmt(r.decode_tokens_per_s ?? r.tokens_per_s)), el("td", { class: "num" }, fmt(r.output_tokens, 0)),
      el("td", { class: "num" }, fmt(r.ms / 1000, 1))))))) : null;
  const answers = done.length ? el("details", { class: "more" }, el("summary", { class: "muted hint" }, "The answers"),
    ...done.map((r) => el("p", {}, el("strong", {}, `${short(r.model)}: `), r.text))) : null;
  $("#bench-out").replaceChildren(...[bars, table, answers].filter(Boolean));
}

$("#bench-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const order = [...document.querySelectorAll("#model-picks input:checked")].map((i) => i.value);
  const prompt = $("#bench-prompt").value.trim();
  if (!order.length) { $("#bench-status").textContent = "Tick at least one model."; return; }
  $("#bench-run").disabled = true;
  results = order.map(() => null);
  renderBench(order);
  for (const [i, model] of order.entries()) {
    $("#bench-status").textContent = `${i + 1} of ${order.length}: loading and running ${short(model)}…`;
    try {
      results[i] = await api("/api/perf/bench", {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model, prompt }),
      });
    } catch (err) {
      results[i] = undefined;
      $("#bench-status").textContent = `✕ ${short(model)}: ${err.message}`;
    }
    renderBench(order);
  }
  $("#bench-run").disabled = false;
  if (!$("#bench-status").textContent.startsWith("✕")) $("#bench-status").textContent = "Done. Hover a bar for details.";
  refreshLive();
});

// ---------- what Lemonade can run ----------
function renderRuntimes(rt) {
  const groups = [
    ["installed", "Runs on this machine"],
    ["installable", "Can be added here (lemonade backends install <recipe>:<backend>)"],
    ["unsupported", "Needs other hardware"],
  ];
  const amd = rt.runtimes.filter((r) => r.amd && r.state !== "installed");
  const byKind = {};
  for (const r of amd) (byKind[r.amd] ||= []).push(r.recipe);
  const total = rt.runtimes.length;
  $("#runtime-summary").textContent = total
    ? `${rt.processor || "This machine"} runs ${rt.counts.installed || 0} of Lemonade's ${total} runtimes; ${rt.counts.installable || 0} more can be added. `
      + (amd.length ? `On AMD hardware Lemonade adds: ${Object.entries(byKind).map(([k, v]) => `${k} (${[...new Set(v)].join(", ")})`).join("; ")}.` : "")
    : "Lemonade did not list its runtimes.";
  $("#runtimes").replaceChildren(...groups.map(([state, title]) => {
    const rows = rt.runtimes.filter((r) => r.state === state);
    if (!rows.length) return null;
    const list = el("ul", { class: "runtime-list" }, rows.map((r) => el("li", {},
      el("code", {}, `${r.recipe} · ${r.backend}`),
      r.amd ? el("span", { class: "amd", title: "Needs AMD hardware" }, `AMD ${r.amd}`) : null,
      el("span", { class: "muted" }, r.description),
      r.tier && !["stable", "core"].includes(r.tier) ? el("span", { class: "muted hint" }, `(${r.tier})`) : null)));
    const heading = `${title} · ${rows.length}`;
    // The long list of other hardware stays folded; what runs here is what matters first.
    return state === "unsupported"
      ? el("details", { class: "more" }, el("summary", {}, el("strong", {}, heading)), list)
      : el("div", {}, el("h3", {}, heading), list);
  }).filter(Boolean));
}

// ---------- load + poll ----------
async function refreshLive() {
  try {
    renderTiles(await api("/api/perf/live"));
  } catch { /* keep the last numbers */ }
}

async function main() {
  let data;
  try {
    data = await api("/api/perf");
  } catch (e) {
    $("#banner").textContent = `The kit server is not answering (${e.message}). Is \`python -m kit\` running?`;
    $("#banner").hidden = false;
    return;
  }
  const hw = data.hardware || {};
  const accel = (hw.devices || []).filter((d) => d.available && d.label !== "CPU").map((d) => `${d.label} (${d.name})`);
  $("#machine-line").textContent = hw.processor
    ? `${hw.processor}${hw.memory ? `, ${hw.memory}` : ""}${accel.length ? ` · accelerators: ${accel.join(", ")}` : ""}. Every number comes from Lemonade on this machine.`
    : "Every number on this page comes from Lemonade on this machine.";
  if (data.error) {
    $("#banner").textContent = data.error;
    $("#banner").hidden = false;
  }
  models = data.models;
  renderPicks();
  renderTiles(data.live);
  renderRuntimes(data.runtimes);
  setInterval(() => { if (!document.hidden) refreshLive(); }, 3000);
}

main();
