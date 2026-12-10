// localhack-kit playground: same input through variant A and B, side by side, every run logged.
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const state = { apps: [], app: null, models: { profile: {}, available: [] }, image: null };

// Which profile role an app's capability uses for its main model (shown as the "default" model).
const ROLE_FOR_ENTRY = { chat: "chat", docs: "chat", voice: "chat", agent: "chat", vision: "vision", imagegen: "image" };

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
  try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { return null; }
}

// ---------- theme (shared key with the app page) ----------
function applyTheme(t) { if (t) document.documentElement.dataset.theme = t; }
applyTheme(store("lk-theme"));
$("#theme-toggle").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  const next = dark ? "light" : "dark";
  applyTheme(next);
  store("lk-theme", next);
});

// ---------- health ----------
async function checkHealth() {
  const banner = $("#health-banner");
  try {
    const h = await api("/api/health");
    $("#profile-badge").textContent = `profile: ${h.profile}`;
    banner.hidden = h.lemonade;
    if (!h.lemonade) { banner.className = "banner down"; banner.textContent = h.error; }
  } catch (e) {
    banner.className = "banner down";
    banner.textContent = `The kit server is not answering (${e.message}).`;
    banner.hidden = false;
  }
}

// ---------- form ----------
const sides = () => [...document.querySelectorAll(".side")];

function defaultModel(app) {
  const role = ROLE_FOR_ENTRY[app.entry] || "chat";
  return (app.models && app.models[role]) || state.models.profile[role] || "";
}

function fillSelects() {
  const app = state.app;
  const def = defaultModel(app);
  // Offer only models that can answer this app: hide the profile's non-LLM roles (embed, stt, tts, image) unless
  // the app's own role is one of them.
  const role = ROLE_FOR_ENTRY[app.entry] || "chat";
  const p = state.models.profile;
  const hidden = new Set(["embed", "stt", "tts", "image"].filter((r) => r !== role).map((r) => p[r]));
  const others = state.models.available.filter((m) => m !== def && !hidden.has(m));
  sides().forEach((side, i) => {
    const ps = $(".prompt", side);
    ps.replaceChildren(...app.prompts.map((p) => el("option", { value: p }, p)));
    // Default: A = system, B = the next prompt file if there is one, so "Run both" compares something right away.
    ps.value = i === 1 && app.prompts.length > 1 ? app.prompts.find((p) => p !== "system") : (app.prompts.includes("system") ? "system" : app.prompts[0]);
    const ms = $(".model", side);
    ms.replaceChildren(
      el("option", { value: "" }, `default${def ? ` (${def})` : ""}`),
      ...others.map((m) => el("option", { value: m }, m)),
    );
  });
}

function selectApp(name) {
  state.app = state.apps.find((a) => a.name === name) || state.apps[0];
  if (!state.app) return;
  $("#app-select").value = state.app.name;
  fillSelects();
  const url = new URL(location.href);
  url.searchParams.set("app", state.app.name);
  history.replaceState(null, "", url);
}

$("#image").addEventListener("change", () => {
  const file = $("#image").files[0];
  const preview = $("#image-preview");
  if (!file) { state.image = null; preview.hidden = true; return; }
  // Same 1280 px downscale as the app page, so A/B timings match what the app sends.
  const img = new Image();
  img.onload = () => {
    const scale = Math.min(1, 1280 / Math.max(img.width, img.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.width * scale);
    canvas.height = Math.round(img.height * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    URL.revokeObjectURL(img.src);
    state.image = canvas.toDataURL("image/jpeg", 0.88);
    preview.src = state.image;
    preview.hidden = false;
  };
  img.src = URL.createObjectURL(file);
});

// ---------- results ----------
function showSide(side, r) {
  const out = $(".out", side);
  out.className = "out";
  $(".data", side).replaceChildren();
  if (r.error) {
    out.classList.add("error");
    out.textContent = r.error;
    $(".meta", side).textContent = "";
    return;
  }
  out.textContent = r.text;
  if (r.data && Object.keys(r.data).length) $(".data", side).append(el("pre", {}, JSON.stringify(r.data, null, 2)));
  KitDiagrams.attach(out, $(".data", side), r.text); // ```mermaid diagrams and $$ math (web/diagrams.js)
  const bits = [r.device ? `${r.model} on ${r.device}${r.backend ? ` (${r.backend})` : ""}` : r.model, `${(r.ms / 1000).toFixed(1)} s`];
  if (r.ttft_s != null) bits.push(`first token ${r.ttft_s.toFixed(2)} s`);
  if (r.tokens != null) bits.push(`${r.tokens} tokens`);
  const tps = r.decode_tokens_per_s ?? r.tokens_per_s;
  if (tps != null) bits.push(`${tps} tok/s`);
  $(".meta", side).textContent = bits.join(" · ");
}

async function runBoth(ev) {
  ev.preventDefault();
  const input = $("#input").value.trim();
  if (!input && !state.image) { $("#input").focus(); return; }
  const variant = (side) => ({ prompt: $(".prompt", side).value, model: $(".model", side).value || null });
  const [a, b] = sides();
  for (const side of sides()) {
    $(".out", side).className = "out pending";
    $(".out", side).textContent = "Running…";
    $(".meta", side).textContent = "";
  }
  $("#run").disabled = true;
  try {
    const r = await api("/api/playground", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ app: state.app.name, input, image: state.image, a: variant(a), b: variant(b) }),
    });
    showSide(a, r.a);
    showSide(b, r.b);
    loadLog();
  } catch (e) {
    for (const side of sides()) showSide(side, { error: e.message });
    checkHealth();
  } finally {
    $("#run").disabled = false;
  }
}

// ---------- log ----------
function setSelect(select, value) {
  if (value == null || value === "") { select.value = ""; return; }
  if (![...select.options].some((o) => o.value === value)) select.append(el("option", { value }, value));
  select.value = value;
}

function refill(entry) {
  if (entry.app !== state.app.name) selectApp(entry.app);
  $("#input").value = entry.input;
  const def = defaultModel(state.app);
  sides().forEach((side, i) => {
    const v = entry[i ? "b" : "a"] || {};
    setSelect($(".prompt", side), v.prompt);
    setSelect($(".model", side), v.model === def ? "" : v.model);
    showSide(side, v);
  });
  window.scrollTo({ top: 0, behavior: "smooth" });
}

async function loadLog() {
  const { entries } = await api("/api/playground/log?limit=30");
  const describe = (v) => (v ? `${v.prompt} · ${v.model || "default"}${v.error ? " · error" : ""}` : "?");
  $("#log-list").replaceChildren(
    ...entries.map((e) =>
      el("li", {}, el("button", { type: "button", onclick: () => refill(e) },
        el("span", { class: "when" }, `${e.ts} · ${e.app}${e.image ? " · 🖼" : ""}`),
        el("span", {}, e.input.length > 140 ? `${e.input.slice(0, 140)}…` : e.input || "(image only)"),
        el("span", { class: "vs" }, `A: ${describe(e.a)}   vs   B: ${describe(e.b)}`),
      )),
    ),
  );
  if (!entries.length) $("#log-list").append(el("li", { class: "muted" }, "No runs yet."));
}

// ---------- boot ----------
async function boot() {
  const [apps, models] = await Promise.all([api("/api/apps"), api("/api/models")]);
  state.apps = apps.apps;
  state.models = models;
  $("#app-select").replaceChildren(...state.apps.map((a) => el("option", { value: a.name }, a.title)));
  selectApp(new URL(location.href).searchParams.get("app") || apps.default);
  await loadLog();
}

$("#pg-form").addEventListener("submit", runBoth);
$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#pg-form").requestSubmit();
});
$("#app-select").addEventListener("change", (e) => selectApp(e.target.value));
boot().catch((e) => { for (const side of sides()) showSide(side, { error: e.message }); });
checkHealth();
setInterval(checkHealth, 15000);
