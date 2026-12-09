// localhack-kit main page. Plain JS, no build step.
// Flow: load apps -> pick app + prompt -> collect input for the app's `ui` -> POST /api/apps/<name>/run -> render.
"use strict";

const $ = (sel) => document.querySelector(sel);
const state = { apps: [], app: null };

// ---------- helpers ----------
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
  if (!res.ok) throw new Error((body && (body.error || body.detail && JSON.stringify(body.detail))) || `HTTP ${res.status}`);
  return body;
}

function store(key, value) {
  try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { return null; }
}

// ---------- theme ----------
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

// ---------- health banner ----------
async function checkHealth() {
  const banner = $("#health-banner");
  try {
    const h = await api("/api/health");
    $("#profile-badge").textContent = `profile: ${h.profile}`;
    if (!h.lemonade) {
      banner.className = "banner down";
      banner.textContent = h.error || `Lemonade is not reachable at ${h.url}.`;
      banner.hidden = false;
    } else if (h.models_missing.length) {
      banner.className = "banner warn";
      banner.replaceChildren(
        "Models not downloaded (Lemonade would fetch them on first use, which needs internet): ",
        ...h.models_missing.flatMap((m, i) => [i ? ", " : "", el("code", {}, `lemonade pull ${m}`)]),
      );
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }
  } catch (e) {
    banner.className = "banner down";
    banner.textContent = `The kit server is not answering (${e.message}). Is \`python -m kit\` running?`;
    banner.hidden = false;
  }
}

// ---------- per-ui input widgets ----------
// Each returns extra fields for the request (or throws a readable Error). Later tasks add image/audio/docs widgets.
const UI = {
  text: { mount() {}, collect: () => ({}) },
  docs: {
    // Drop zone: files upload right away to /api/apps/<app>/docs; questions then run against them.
    mount(root, app) {
      const input = el("input", { type: "file", multiple: "", accept: ".pdf,.md,.txt", hidden: "" });
      const chips = el("div", { class: "chips" });
      const clearBtn = el("button", { type: "button", class: "secondary", hidden: "" }, "Clear documents");
      const zone = el("div", { class: "drop", tabindex: "0", role: "button" },
        el("strong", {}, "Drop PDFs, .md or .txt here"), " or click to choose files", input);

      const docsUrl = `/api/apps/${encodeURIComponent(app.name)}/docs`;
      const show = (files, errors = {}) => {
        chips.replaceChildren(
          ...Object.entries(files).map(([f, n]) => el("span", { class: "chip" }, `📄 ${f} · ${n} chunks`)),
          ...Object.entries(errors).map(([f, msg]) => el("span", { class: "chip bad", title: msg }, `⚠ ${msg}`)),
        );
        clearBtn.hidden = !Object.keys(files).length;
      };
      const refresh = async (errors) => show((await api(`${docsUrl}?session=default`)).files, errors);
      const upload = async (fileList) => {
        if (!fileList.length) return;
        const form = new FormData();
        for (const f of fileList) form.append("files", f);
        form.append("session", "default");
        zone.classList.add("over");
        zone.firstChild.textContent = `Reading ${fileList.length} file(s)…`;
        try {
          const r = await api(docsUrl, { method: "POST", body: form });
          await refresh(r.errors);
        } catch (e) {
          show({}, { upload: e.message });
        } finally {
          zone.classList.remove("over");
          zone.firstChild.textContent = "Drop PDFs, .md or .txt here";
        }
      };

      zone.addEventListener("click", () => input.click());
      zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
      input.addEventListener("change", () => upload([...input.files]));
      zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("over"));
      zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); upload([...e.dataTransfer.files]); });
      clearBtn.addEventListener("click", async () => { await api(`${docsUrl}?session=default`, { method: "DELETE" }); show({}); });

      root.append(zone, el("div", { class: "row" }, chips, clearBtn));
      $("#input").placeholder = "Ask about your documents… (leave empty with the quiz prompt for a general quiz)";
      refresh().catch(() => {});
    },
    // Empty input is fine for prompts like quiz; the label is shown as the card title.
    collect: () => ($("#input").value.trim() ? {} : { label: `(${$("#prompt-select").value})` }),
  },
};
function widget() { return UI[state.app.ui] || UI.text; }

// ---------- result rendering ----------
// Renders `data` from the capability. Later tasks register renderers (tables, steps, images).
const DATA_RENDERERS = [
  // docs: list the excerpts the answer was built from.
  (root, data) => {
    if (!Array.isArray(data.sources)) return false;
    root.append(el("div", { class: "chips" },
      el("span", { class: "muted hint" }, "Sources:"),
      ...data.sources.map((s) => el("span", { class: "chip", title: `similarity ${s.score}` }, s.page ? `${s.file} p.${s.page}` : s.file))));
    return true;
  },
];
function renderData(container, data) {
  container.replaceChildren();
  if (!data || !Object.keys(data).length) return;
  for (const r of DATA_RENDERERS) if (r(container, data)) return;
  container.append(el("pre", {}, JSON.stringify(data, null, 2)));
}

function addResultCard(question) {
  const card = $("#result-tpl").content.firstElementChild.cloneNode(true);
  card.classList.add("pending");
  card.querySelector(".question").textContent = question;
  card.querySelector(".answer").textContent = "Thinking…";
  $("#results").prepend(card);
  return card;
}

function fillResult(card, r) {
  card.classList.remove("pending");
  card.querySelector(".answer").textContent = r.text;
  renderData(card.querySelector(".data"), r.data);
  const bits = [r.model, `${(r.ms / 1000).toFixed(1)} s`];
  if (r.tokens != null) bits.push(`${r.tokens} tokens`);
  card.querySelector(".meta").textContent = bits.join(" · ");
}

function failResult(card, message) {
  card.classList.remove("pending");
  card.classList.add("error");
  card.querySelector(".answer").textContent = message;
}

// ---------- app selection ----------
function selectApp(name) {
  state.app = state.apps.find((a) => a.name === name) || state.apps[0];
  if (!state.app) return;
  $("#app-select").value = state.app.name;
  $("#app-title").textContent = state.app.title;
  $("#app-desc").textContent = state.app.description;
  document.title = `${state.app.title} · localhack-kit`;

  const ps = $("#prompt-select");
  ps.replaceChildren(...state.app.prompts.map((p) => el("option", { value: p }, p)));
  ps.value = state.app.prompts.includes("system") ? "system" : state.app.prompts[0];

  $("#extra-inputs").replaceChildren();
  $("#input").placeholder = "Type your question…";
  widget().mount($("#extra-inputs"), state.app);
  $("#results").replaceChildren();

  const url = new URL(location.href);
  url.searchParams.set("app", state.app.name);
  history.replaceState(null, "", url);
}

async function loadApps() {
  const body = await api("/api/apps");
  state.apps = body.apps;
  $("#app-select").replaceChildren(...state.apps.map((a) => el("option", { value: a.name }, a.title)));
  const wanted = new URL(location.href).searchParams.get("app") || body.default;
  selectApp(wanted);
}

// ---------- run ----------
async function send(ev) {
  ev.preventDefault();
  if (!state.app) return;
  const input = $("#input").value.trim();
  let extra;
  try { extra = await widget().collect(); } catch (e) { failResult(addResultCard(input || "…"), e.message); return; }
  if (!input && !Object.keys(extra).length) { $("#input").focus(); return; }

  const card = addResultCard(input || extra.label || "…");
  delete extra.label;
  const btn = $("#send");
  btn.disabled = true;
  try {
    const r = await api(`/api/apps/${encodeURIComponent(state.app.name)}/run`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ input, prompt: $("#prompt-select").value, ...extra }),
    });
    fillResult(card, r);
    $("#input").value = "";
  } catch (e) {
    failResult(card, e.message);
    checkHealth();
  } finally {
    btn.disabled = false;
  }
}

$("#run-form").addEventListener("submit", send);
$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#run-form").requestSubmit();
});
$("#app-select").addEventListener("change", (e) => selectApp(e.target.value));

loadApps().catch((e) => failResult(addResultCard("Loading apps"), e.message));
checkHealth();
setInterval(checkHealth, 10000);
