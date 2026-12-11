// localhack-kit: what every page shares. Loaded before each page's own script.
//  - ⌘K / Ctrl+K command palette: jump to any app or page, switch the theme, plus commands the page adds
//    (window.kitPalette.provide(() => [{title, hint, run}]) – asked each time the palette opens).
//  - "?" lists the keyboard shortcuts; "/" focuses the page's main input.
//  - A Lemonade status dot in the header (GET /api/health every 15 s) and the current page marked in the nav.
"use strict";

(() => {
  const PAGES = [
    { title: "Workspace", hint: "all tools in one responsive page, including Miso and routing", href: "workspace.html" },
    { title: "🏠 Inbox", hint: "your private inbox, briefing and agent", href: "homebase.html" },
    { title: "Find my model", hint: "the smallest local model that does your job", href: "handpicked.html" },
    { title: "Helper", hint: "ask Hand Picked for a task", href: "pet.html" },
    { title: "🔀 Routing", hint: "watch the GAIA agent route each request: skill group, tools, model", href: "routing.html" },
    { title: "App page", hint: "ask the current app", href: "index.html" },
    { title: "Playground", hint: "compare two prompts or models side by side", href: "playground.html" },
    { title: "Performance", hint: "Lemonade's live speed and cache counters", href: "performance.html" },
    { title: "🏁 Benchmark", hint: "graded tasks on every local model", href: "bench.html" },
    { title: "⚙ Settings", hint: "models, tools, voice, router", href: "settings.html" },
    { title: "📖 Explorer", hint: "every capability and how Lemonade works", href: "explorer.html" },
  ];
  const providers = [];
  let apps = null;

  function h(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (v !== false && v != null) node.setAttribute(k, v);
    }
    for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return node;
  }
  const typing = (e) => {
    const t = e.target;
    return t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
  };
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const mod = isMac ? "⌘" : "Ctrl";

  // ---------- theme (web/themes.css): <html data-theme="…">, none = default; kept in this browser only ----------
  const THEMES = [
    ["default", "Default (yellow)"], ["teal", "Teal"], ["light", "Light"], ["dark", "Dark"], ["oled", "OLED black"], ["oledsky", "OLED Sky"],
    ["contrast", "High contrast (projector)"], ["sky", "Sky"], ["midnight", "Midnight"], ["deepblue", "Deep Blue"],
    ["glass", "Glass"], ["liquid", "Liquid Glass"],
  ];
  const stored = () => { try { return localStorage.getItem("lk-theme"); } catch { return null; } };
  function applyTheme(t) {
    if (t && t !== "default" && THEMES.some(([id]) => id === t)) document.documentElement.dataset.theme = t;
    else delete document.documentElement.dataset.theme;
  }
  function setTheme(t) {
    applyTheme(t);
    try { localStorage.setItem("lk-theme", document.documentElement.dataset.theme || "default"); } catch { /* private mode */ }
    document.dispatchEvent(new CustomEvent("kit-theme"));
  }
  const isLight = () => getComputedStyle(document.documentElement).colorScheme.trim() === "light";
  applyTheme(stored());
  window.kitTheme = { THEMES, current: () => document.documentElement.dataset.theme || "default", set: setTheme, isLight };
  document.getElementById("theme-toggle")?.addEventListener("click", () => setTheme(isLight() ? "default" : "light"));

  // ---------- palette ----------
  const input = h("input", { type: "text", class: "lk-pal-input", placeholder: "Type a command, an app or a page…",
    "aria-label": "Command", role: "combobox", "aria-expanded": "true", "aria-controls": "lk-pal-list", autocomplete: "off" });
  const list = h("ul", { class: "lk-pal-list", id: "lk-pal-list", role: "listbox" });
  const dialog = h("dialog", { class: "card lk-palette", "aria-label": "Command palette" }, input, list,
    h("p", { class: "lk-pal-foot muted hint" }, "↑↓ to pick · Enter to run · Esc to close"));
  let items = [];
  let shown = [];
  let active = 0;

  async function loadApps() {
    if (apps) return apps;
    try {
      const res = await fetch("/api/apps");
      apps = res.ok ? (await res.json()).apps : [];
    } catch { apps = []; }
    return apps;
  }

  function base() {
    const here = location.pathname.split("/").pop() || "index.html";
    const out = PAGES.filter((p) => p.href !== here).map((p) => ({ title: `Go to ${p.title}`, hint: p.hint, group: "Pages",
      run: () => { location.href = p.href; } }));
    for (const a of apps || []) {
      out.push({ title: `Open ${a.title}`, hint: a.description, group: "Apps", run: () => { location.href = `index.html?app=${encodeURIComponent(a.name)}`; } });
    }
    const theme = document.getElementById("theme-toggle");
    if (theme) out.push({ title: "Switch dark / light", hint: "theme", group: "Page", run: () => theme.click() });
    for (const [id, name] of THEMES) {
      out.push({ title: `Theme: ${name}`, hint: id === kitTheme.current() ? "in use" : "theme", group: "Page", run: () => setTheme(id) });
    }
    out.push({ title: "Keyboard shortcuts", hint: "?", group: "Page", run: () => help.showModal() });
    return out;
  }

  // Every word typed must start a word in the title or hint (or appear in it); titles that start with it rank first.
  function score(item, q) {
    if (!q) return 1;
    const title = item.title.toLowerCase();
    const hay = `${title} ${item.hint || ""} ${item.group || ""}`.toLowerCase();
    let s = 0;
    for (const w of q.toLowerCase().split(/\s+/).filter(Boolean)) {
      const i = hay.indexOf(w);
      if (i < 0) return 0;
      s += i === 0 ? 4 : /\W/.test(hay[i - 1]) ? 2 : 1;
      if (title.includes(w)) s += 3; // the title says it: rank above a hint that mentions it
    }
    return s;
  }

  function render() {
    const q = input.value.trim();
    shown = items.map((it) => [score(it, q), it]).filter(([s]) => s > 0).sort((a, b) => b[0] - a[0]).map(([, it]) => it).slice(0, 40);
    active = Math.min(active, Math.max(0, shown.length - 1));
    list.replaceChildren(...(shown.length ? shown.map((it, i) => {
      const li = h("li", { role: "option", id: `lk-pal-${i}`, "aria-selected": String(i === active), class: i === active ? "on" : "" },
        h("span", { class: "lk-pal-title" }, it.title),
        it.hint ? h("span", { class: "lk-pal-hint" }, it.hint) : null,
        it.group ? h("span", { class: "lk-pal-group" }, it.group) : null);
      li.addEventListener("mousemove", () => { if (active !== i) { active = i; render(); } });
      li.addEventListener("click", () => runItem(it));
      return li;
    }) : [h("li", { class: "lk-pal-empty" }, "Nothing matches.")]));
    input.setAttribute("aria-activedescendant", shown.length ? `lk-pal-${active}` : "");
    const on = list.querySelector("li.on");
    if (on) on.scrollIntoView({ block: "nearest" });
  }

  function runItem(it) {
    dialog.close();
    Promise.resolve().then(() => it.run());
  }

  async function open() {
    if (dialog.open) return;
    await loadApps();
    items = base();
    for (const p of providers) {
      try { items.push(...(p() || [])); } catch { /* a page's commands must not break the palette */ }
    }
    input.value = "";
    active = 0;
    render();
    dialog.showModal();
    input.focus();
  }

  input.addEventListener("input", () => { active = 0; render(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { active = Math.min(shown.length - 1, active + 1); render(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { active = Math.max(0, active - 1); render(); e.preventDefault(); }
    else if (e.key === "Enter" && shown[active]) { runItem(shown[active]); e.preventDefault(); }
  });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });

  // ---------- shortcuts help ----------
  const keys = [[`${mod} K`, "command palette: apps, pages, models, tools, export"], [`${mod} Enter`, "send (app page)"],
    ["/", "focus the question box"], ["?", "this list"], ["Esc", "close a dialog"]];
  const help = h("dialog", { class: "card lk-help", "aria-label": "Keyboard shortcuts" },
    h("h2", {}, "Keyboard shortcuts"),
    h("table", {}, h("tbody", {}, keys.map(([k, what]) => h("tr", {}, h("th", {}, h("kbd", {}, k)), h("td", {}, what))))),
    h("div", { class: "row" }, h("span"), h("button", { type: "button", class: "secondary" }, "Close")));
  help.querySelector("button").addEventListener("click", () => help.close());

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (dialog.open) dialog.close(); else open();
      return;
    }
    if (typing(e) || e.metaKey || e.ctrlKey || e.altKey || dialog.open || help.open) return;
    if (e.key === "?") { e.preventDefault(); help.showModal(); }
    else if (e.key === "/") {
      const box = document.querySelector("#input, #bench-prompt, textarea, input[type=text]");
      if (box) { e.preventDefault(); box.focus(); }
    }
  });

  // ---------- header: palette button, Lemonade status, current page ----------
  function header() {
    const links = document.querySelector(".topbar .links");
    if (!links) return;
    const here = location.pathname.split("/").pop() || "index.html";
    for (const a of links.querySelectorAll("a[href]")) {
      if (a.getAttribute("href").split("?")[0] === here) a.setAttribute("aria-current", "page");
    }
    const dot = h("span", { class: "lk-status", role: "status", title: "Checking Lemonade…" }, h("i", { "aria-hidden": "true" }), "Lemonade");
    const btn = h("button", { type: "button", class: "ghost lk-pal-btn", title: `Command palette (${mod} K)`, "aria-label": "Open the command palette" },
      `${mod} K`);
    btn.addEventListener("click", open);
    links.prepend(dot);
    links.append(btn);
    async function check() {
      let ok = false; let why = "";
      try {
        const res = await fetch("/api/health");
        const body = await res.json();
        ok = Boolean(body.lemonade);
        why = ok ? `Lemonade answers at ${body.url}` + (body.models_missing && body.models_missing.length ? ` · not downloaded: ${body.models_missing.join(", ")}` : "")
          : `Lemonade is not answering at ${body.url}. Start the Lemonade app.`;
        if (ok && body.models_missing && body.models_missing.length) ok = "warn";
      } catch { why = "The kit server is not answering."; }
      dot.className = `lk-status ${ok === true ? "ok" : ok === "warn" ? "warn" : "bad"}`;
      dot.title = why;
      dot.lastChild.textContent = ok === true ? "Lemonade" : ok === "warn" ? "Lemonade · models missing" : "Lemonade down";
    }
    check();
    setInterval(() => { if (!document.hidden) check(); }, 15000);
  }

  window.kitPalette = { open, provide: (fn) => providers.push(fn) };
  const start = () => { document.body.append(dialog, help); header(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
