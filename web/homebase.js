// Homebase: action-card timeline, ask box, tool wall and demo reel. Every call goes to this machine's kit API.
(() => {
  const APP = "homebase";
  const used = new Set();
  const $ = (id) => document.getElementById(id);

  function node(tag, attrs = {}, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "onclick") n.addEventListener("click", v);
      else n.setAttribute(k, v);
    }
    for (const k of kids.flat()) if (k != null) n.append(k instanceof Node ? k : String(k));
    return n;
  }

  async function getJSON(url, opts) {
    const r = await fetch(url, opts);
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || `${r.status} ${r.statusText}`);
    return body;
  }

  function updateCounter() {
    $("counter").textContent = `${used.size} tool${used.size === 1 ? "" : "s"} used · 0 bytes to the cloud`;
  }

  function light(steps) {
    document.querySelectorAll(".tool.now").forEach((t) => t.classList.remove("now"));
    for (const s of steps || []) {
      used.add(s.tool);
      const t = document.querySelector(`.tool[data-tool="${CSS.escape(s.tool)}"]`);
      if (t) t.classList.add("used", "now");
    }
    updateCounter();
  }

  function stepsList(steps) {
    if (!steps || !steps.length) return node("p", { class: "muted" }, "No tool calls.");
    return node("ol", { class: "steps" }, steps.map((s) =>
      node("li", {}, node("code", {}, `${s.tool}(${JSON.stringify(s.args || {})})`), " → ",
        String(s.result ?? "").replace(/\s+/g, " ").slice(0, 160))));
  }

  async function run(input) {
    const r = await getJSON(`/api/apps/${APP}/run`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ input, tools: true, session: "homebase" }),
    });
    const steps = (r.data && Array.isArray(r.data.steps)) ? r.data.steps : [];
    light(steps);
    return { text: r.text || r.output || "", steps };
  }

  async function ask(input) {
    const box = $("answer");
    box.replaceChildren(node("p", { class: "muted" }, `Thinking: ${input}`));
    try {
      const { text, steps } = await run(input);
      box.replaceChildren(node("p", { class: "muted" }, input), node("div", { class: "answer" }, text), stepsList(steps));
    } catch (e) {
      box.replaceChildren(node("p", { class: "chip bad" }, String(e.message || e)));
    }
  }

  function actionCard(c) {
    const out = node("div", { class: "out" });
    const actions = (c.actions || []).map((a) => {
      const prompt = `Run ${a.tool} with ${JSON.stringify(a.args || {})}`;
      return node("button", {
        type: "button", class: "ghost", title: prompt,
        onclick: async (ev) => {
          ev.target.disabled = true;
          out.textContent = `Running ${a.tool}…`;
          try {
            const { text, steps } = await run(prompt);
            out.replaceChildren(node("div", {}, text), stepsList(steps));
          } catch (e) {
            out.textContent = `${prompt}\n${e.message || e}`;
            ev.target.disabled = false;
          }
        },
      }, a.label || a.tool);
    });
    return node("article", { class: "acard" },
      node("div", { class: "meta" }, [c.source, c.type].filter(Boolean).join(" · ")),
      node("div", { class: "title" }, c.title || "(untitled)"),
      c.summary ? node("div", {}, c.summary) : null,
      actions.length ? node("div", { class: "actions" }, actions) : null,
      out);
  }

  async function loadFeed() {
    try {
      const { cards } = await getJSON("/api/homebase/feed");
      $("timeline").replaceChildren(...(cards.length ? cards.map(actionCard)
        : [node("p", { class: "muted" }, "Nothing in the inbox yet.")]));
    } catch (e) {
      $("timeline").replaceChildren(node("p", { class: "muted" }, `Feed: ${e.message || e}`));
    }
  }

  async function loadTools() {
    try {
      const { tools } = await getJSON("/api/homebase/tools");
      const groups = {};
      for (const t of tools) (groups[t.group] ||= []).push(t);
      const names = Object.keys(groups).sort();
      $("wall").replaceChildren(...(names.length ? names.map((g) => node("div", { class: "group" },
        node("h3", {}, `${g} · ${groups[g].length}`),
        node("div", { class: "tools" }, groups[g].map((t) =>
          node("span", { class: used.has(t.name) ? "tool used" : "tool", "data-tool": t.name, title: t.description || t.name }, t.name)))))
        : [node("p", { class: "muted" }, "No tools found in apps/homebase/skills.")]));
      $("wall").prepend(node("p", { class: "muted" }, `${tools.length} tools in ${names.length} groups`));
    } catch (e) {
      $("wall").replaceChildren(node("p", { class: "muted" }, `Tools: ${e.message || e}`));
    }
  }

  async function loadHealth() {
    try {
      const h = await getJSON("/api/health");
      const off = h.offline && (h.offline.on ?? h.offline.enabled ?? h.offline.active);
      $("offline-chip").textContent = off === false ? "offline guard: off" : "offline guard: on";
      $("offline-chip").className = off === false ? "chip bad" : "chip";
    } catch {
      $("offline-chip").textContent = "offline guard: unknown";
    }
  }

  async function reelPrompts() {
    try { return (await getJSON("/api/homebase/demo")).prompts || []; } catch { return []; }
  }

  let reelRunning = false;
  async function demoReel() {
    if (reelRunning) { reelRunning = false; return; }
    const prompts = window.HOMEBASE_DEMO || (await reelPrompts());
    if (!prompts.length) { $("reel-status").textContent = "No demo prompts found (apps/homebase/demo.yaml)."; return; }
    reelRunning = true;
    $("reel-btn").textContent = "■ Stop reel";
    for (let i = 0; i < prompts.length && reelRunning; i++) {
      $("reel-status").textContent = `${i + 1} / ${prompts.length}`;
      $("ask-input").value = prompts[i];
      await ask(prompts[i]);
    }
    reelRunning = false;
    $("reel-btn").textContent = "▶ Demo reel";
    $("reel-status").textContent = "Reel done.";
    loadFeed();
  }

  $("ask-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const v = $("ask-input").value.trim();
    if (v) ask(v).then(loadFeed);
  });
  $("reel-btn").addEventListener("click", demoReel);

  updateCounter();
  loadHealth();
  loadTools();
  loadFeed();
})();
