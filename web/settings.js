// localhack-kit settings page: GET /api/settings, each change is a PUT that is saved and applied at once.
"use strict";

const $ = (sel) => document.querySelector(sel);
let current = null; // the last GET/PUT answer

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
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
  } catch { return null; }
  return null;
}

// ---------- theme (web/common.js keeps it; this select lists every theme in web/themes.css) ----------
$("#theme").replaceChildren(...kitTheme.THEMES.map(([id, name]) => new Option(name, id)));
$("#theme").value = kitTheme.current();
$("#theme").addEventListener("change", (e) => kitTheme.set(e.target.value));
document.addEventListener("kit-theme", () => { $("#theme").value = kitTheme.current(); });

// ---------- saving ----------
function status(key, text, cls = "") {
  const s = document.querySelector(`.status[data-for="${key}"]`);
  if (!s) return;
  s.className = `status ${cls}`;
  s.textContent = text;
  if (cls === "ok") setTimeout(() => { if (s.textContent === text) s.textContent = ""; }, 4000);
}

async function save(key, changes, control) {
  status(key, "saving…");
  if (control) control.disabled = true;
  try {
    current = await api("/api/settings", {
      method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(changes),
    });
    render();
    if (changes.profile) loadRouter(); else renderRouter(); // another profile has other routes
    status(key, "✓ saved, applies now", "ok");
  } catch (e) {
    render(); // back to what the server has
    status(key, `✕ ${e.message}`, "bad");
  } finally {
    if (control) control.disabled = false;
  }
}

const pinnedNote = (key, what) => (current.pinned[key]
  ? `${current.pinned[key]} set this for the current run. What you pick here applies now, and from the next start
     once the kit is started without ${current.pinned[key]}.`
  : what);

// ---------- rendering ----------
let loaded = {}; // model -> device, from /api/hardware

function roleRow(r) {
  const short = (m) => (routerState && m === routerState.name
    ? "Kit-Router · Lemonade picks per prompt" : m.replace(/-GGUF$/, ""));
  const select = el("select", { id: `role-${r.role}`, "aria-label": r.name });
  select.append(el("option", { value: "" }, r.default ? `profile default · ${short(r.default)}` : "profile default · (none)"));
  for (const m of r.choices) if (m !== r.default) select.append(el("option", { value: m }, short(m)));
  if (r.model && r.model !== r.default && !r.choices.includes(r.model)) {
    select.append(el("option", { value: r.model }, `${short(r.model)} (not downloaded)`));
  }
  select.value = r.model === r.default ? "" : r.model;
  select.addEventListener("change", () => save(r.role, { models: { [r.role]: select.value } }, select));
  const where = loaded[r.model] ? `in memory on the ${loaded[r.model]}` : "";
  const note = !r.choices.length
    ? `No downloaded model has the “${r.label}” label.`
    : `${r.choices.length} downloaded model${r.choices.length === 1 ? "" : "s"} fit${r.choices.length === 1 ? "s" : ""}${where ? ` · ${where}` : ""}`;
  return el("div", { class: "field" },
    el("label", { for: `role-${r.role}` }, r.name),
    el("div", { class: "control" }, select, el("span", { class: "status", "data-for": r.role })),
    el("p", { class: "note" }, note));
}

function render() {
  const s = current;
  $("#file").textContent = s.file.split(/[\\/]/).slice(-2).join("/");
  $("#profile").replaceChildren(...s.profiles.map((p) => el("option", { value: p }, p)));
  $("#profile").value = s.profile;
  $("#profile-note").textContent = pinnedNote("profile", `profiles/${s.profile}.yaml`);
  $("#roles").replaceChildren(...s.roles.map(roleRow));

  $("#thinking").checked = s.thinking;
  $("#thinking").disabled = Boolean(s.pinned.thinking);
  if (s.pinned.thinking) {
    $("#thinking-note").textContent = `${s.pinned.thinking} decides for this run (unset it to use this switch).`;
    $("#thinking-note").classList.add("warn");
  }
  $("#voice").replaceChildren(...s.voices.map((v) => el("option", { value: v }, v)));
  if (!s.voices.includes(s.voice)) $("#voice").append(el("option", { value: s.voice }, s.voice));
  $("#voice").value = s.voice;
  $("#app").replaceChildren(...s.apps.map((a) => el("option", { value: a.name }, a.title)));
  $("#app").value = s.app;
  $("#app-note").textContent = pinnedNote("app", "The app the main page opens with.");
  $("#homebase-check").max = String(s.homebase_check_max);
  $("#homebase-check").value = String(s.homebase_check_minutes);

  $("#tools").replaceChildren(...s.toolbox.map((t) => {
    const box = el("input", { type: "checkbox", id: `tool-${t.name}` });
    box.checked = t.on;
    box.addEventListener("change", () => save("toolbox", { toolbox: { [t.name]: box.checked } }, box));
    return el("label", { class: "switch tool", for: `tool-${t.name}` }, box,
      el("span", {}, el("code", {}, t.name), el("br"), el("span", { class: "muted" }, t.about + (t.needs ? ` (needs ${t.needs})` : ""))));
  }));

  const models = (m) => (Object.keys(m).length ? Object.entries(m).map(([k, v]) => `${k}: ${v}`).join(", ") : "—");
  $("#apps").replaceChildren(...s.apps.map((a) => el("tr", {},
    el("td", {}, el("a", { href: `./?app=${encodeURIComponent(a.name)}` }, a.title), el("br"), el("code", {}, a.name)),
    el("td", {}, a.entry), el("td", {}, models(a.models)), el("td", {}, a.voice || "—"),
    el("td", {}, a.hands_free ? "on" : "—"))));
}

// ---------- Lemonade's router (kit/router.py) ----------
let routerState = null;
const shortModel = (m) => String(m || "").replace(/-GGUF$/, "");

async function loadRouter() {
  try {
    routerState = await api("/api/router");
  } catch (e) {
    routerState = { configured: false, error: e.message };
  }
  render(); // the chat model list names the router once its name is known
  renderRouter();
}

function renderRouter() {
  const r = routerState;
  if (!r) return;
  $("#router-profile").textContent = current.profile;
  const inUse = current.roles.some((x) => x.role === "chat" && x.model === r.name);
  const state = !r.configured ? "This profile has no router: block."
    : r.error ? `✕ ${r.error}`
    : r.current ? (inUse ? "✓ registered and answering chat" : "✓ registered in Lemonade")
    : r.registered ? "registered, but older than the profile's routes" : "not registered in Lemonade yet";
  $("#router-state").textContent = state;
  $("#router-state").className = r.error ? "bad" : "";
  $("#router-register").hidden = !r.configured || Boolean(r.error) || r.current;
  $("#router-register").textContent = r.registered ? "Update in Lemonade" : "Register in Lemonade";
  $("#router-use").hidden = !r.current;
  $("#router-use").textContent = inUse ? "Stop using it for chat" : "Use it for chat";
  $("#router-note").textContent = r.configured && !r.error
    ? (inUse
      ? "Answers show the rule and the model that answered. Apps with their own model in app.yaml keep it."
      : "Registering only writes the router's definition into Lemonade; it downloads nothing.")
    : "";
  const routing = r.policy ? r.policy.routing : null;
  $("#router-routes").replaceChildren(...(routing ? [
    ...routing.rules.map((x) => el("li", {}, el("code", {}, x.id), " → ", el("span", { class: "model" }, shortModel(x.route_to)))),
    el("li", {}, el("code", {}, "anything else"), " → ", el("span", { class: "model" }, shortModel(routing.default_model))),
    ...(r.skipped || []).map((x) => el("li", { class: "muted" }, el("code", {}, x.id),
      ` left out: ${shortModel(x.model)} is not downloaded (lemonade pull ${x.model})`)),
  ] : []));
  $("#router-test").hidden = !routing;
}

$("#router-register").addEventListener("click", async (e) => {
  e.target.disabled = true;
  status("router", "registering…");
  try {
    routerState = await api("/api/router/register", { method: "POST" });
    current = await api("/api/settings"); // the router is now a chat model choice
    render();
    renderRouter();
    status("router", "✓ registered", "ok");
  } catch (err) {
    status("router", `✕ ${err.message}`, "bad");
  } finally {
    e.target.disabled = false;
  }
});

$("#router-use").addEventListener("click", async (e) => {
  const inUse = current.roles.some((x) => x.role === "chat" && x.model === routerState.name);
  await save("router", { models: { chat: inUse ? "" : routerState.name } }, e.target);
  renderRouter();
});

$("#router-test").addEventListener("submit", async (e) => {
  e.preventDefault();
  const prompt = $("#router-prompt").value.trim() || $("#router-prompt").placeholder;
  status("router-test", "asking Lemonade…");
  try {
    const d = await api("/api/router/explain", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ prompt }),
    });
    status("router-test", "");
    const checks = d.trace.map((t) => el("li", { class: t.result ? "yes" : "muted" },
      t.result ? "✓ " : "· ", t.label ? `${t.condition.replace("classifier:", "")} “${t.label}”` : t.condition,
      t.score != null ? [` ${t.score.toFixed(2)}`, el("span", { class: "bar", style: `width:${Math.round(t.score * 80)}px` })] : null));
    $("#router-result").replaceChildren(
      el("div", {}, "→ ", el("span", { class: "model" }, shortModel(d.model)), " · rule ", el("code", {}, d.rule)),
      el("ul", { class: "trace" }, checks));
  } catch (err) {
    status("router-test", `✕ ${err.message}`, "bad");
  }
});

async function renderMachine() {
  const [health, access] = await Promise.all([api("/api/health").catch(() => null), api("/api/access").catch(() => null)]);
  const o = current.offline;
  const rows = [
    ["Lemonade", health && health.lemonade
      ? [el("code", {}, current.lemonade.url), " · reachable"]
      : [el("code", {}, current.lemonade.url), ` · not reachable${current.lemonade.error ? `: ${current.lemonade.error}` : ""}`],
      "LOCALHACK_LEMONADE_URL, or lemonade_url in config.yaml"],
    ["Offline guard", o.on ? `on since ${o.since} · ${o.blocked} connection${o.blocked === 1 ? "" : "s"} blocked` : "off: the kit could reach the internet",
      "Start with LOCALHACK_OFFLINE=0 to turn it off (not recommended)"],
    ["Phones (LAN mode)", access && access.lan ? `on · ${access.urls.map((u) => new URL(u).host).join(", ")}` : "off: only this computer can open the kit",
      "python -m kit --lan (HTTPS + access token)"],
  ];
  $("#machine").replaceChildren(...rows.flatMap(([k, v, how]) => [
    el("dt", {}, k), el("dd", {}, ...[].concat(v), el("br"), el("span", { class: "muted hint" }, `Change: ${how}`))]));
}

async function main() {
  try {
    current = await api("/api/settings");
  } catch (e) {
    $("#banner").textContent = `The kit server is not answering (${e.message}). Is \`python -m kit\` running?`;
    $("#banner").hidden = false;
    return;
  }
  if (current.lemonade.error) {
    $("#banner").textContent = `Lemonade is not reachable, so no model lists: ${current.lemonade.error}`;
    $("#banner").hidden = false;
  }
  try {
    const hw = await api("/api/hardware");
    loaded = Object.fromEntries((hw.loaded || []).map((m) => [m.model, m.device]));
  } catch { /* no device notes */ }
  render();
  renderMachine();
  loadRouter();
}

$("#profile").addEventListener("change", (e) => save("profile", { profile: e.target.value }, e.target));
$("#thinking").addEventListener("change", (e) => save("thinking", { thinking: e.target.checked }, e.target));
$("#voice").addEventListener("change", (e) => save("voice", { voice: e.target.value }, e.target));
$("#app").addEventListener("change", (e) => save("app", { app: e.target.value }, e.target));
$("#homebase-check").addEventListener("change", (e) => {
  const minutes = Number(e.target.value);
  if (!Number.isInteger(minutes)) { render(); status("homebase_check_minutes", "✕ a whole number of minutes", "bad"); return; }
  save("homebase_check_minutes", { homebase_check_minutes: minutes }, e.target);
});

// ▶ Try: speak a sentence in the picked voice (through the start app, whose `voice:` is ignored for this).
const tryPlayer = new Audio();
$("#try-voice").addEventListener("click", async () => {
  const btn = $("#try-voice");
  btn.disabled = true;
  status("voice", "speaking…");
  try {
    const res = await fetch(`/api/apps/${encodeURIComponent(current.app)}/speak`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ text: "Hello. This is how your answers will sound.", voice: $("#voice").value }),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `HTTP ${res.status}`);
    tryPlayer.src = URL.createObjectURL(await res.blob());
    await tryPlayer.play();
    status("voice", "");
  } catch (e) {
    status("voice", `✕ ${e.message}`, "bad");
  } finally {
    btn.disabled = false;
  }
});

main();
