// Adapted from localhack-kit PR #112 (9ff3cbd). The prompt goes to Lemonade's router, which picks a model; the agent
// model picks 1–3 of the 18 skill groups, then the tools inside them; the tools' results become the answer. Wires join
// the stages and a light runs along the route that was taken. Replays the recorded demo
// (apps/homebase/demo-recording.json, every tool) or routes a question live. Click a skill group to open it.
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const h = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "onclick") n.addEventListener("click", v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids.flat()) if (k != null) n.append(k instanceof Node ? k : String(k));
    return n;
  };
  const SVG = "http://www.w3.org/2000/svg";
  const s = (tag, attrs = {}) => {
    const n = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // One icon per skill group (apps/homebase/skills/<group>.py).
  const GROUPS = {
    email: ["📧", "Email"], calendar: ["📅", "Calendar"], money: ["💶", "Money"], documents: ["📄", "Documents"],
    forms: ["📝", "Forms"], people: ["👥", "People"], travel: ["✈️", "Travel"], tasks: ["✅", "Tasks"],
    security: ["🛡️", "Security"], photos: ["📷", "Photos"], car: ["🚗", "Car"], home: ["🏠", "Home"],
    health: ["❤️", "Health"], language: ["🌐", "Language"], shopping: ["🛒", "Shopping"], notes: ["🗒️", "Notes"],
    intake: ["📥", "Intake"], prefs: ["⚙️", "Preferences"],
  };
  const group = (g) => GROUPS[g] || ["🧩", g || "other"];
  // The models Lemonade's router can pick (profiles/<profile>.yaml router:), told apart by name. Order matters.
  const MODEL_KINDS = [
    [/VL|vision/i, "👁️", "Vision", "photos and screenshots"],
    [/med/i, "🩺", "Medical", "health questions"],
    [/Instruct|chat/i, "💬", "Everyday", "fast, picks the tools"],
    [/.*/, "🧠", "Reasoning", "thinks step by step"],
  ];
  const kind = (name) => MODEL_KINDS.find(([re]) => re.test(name || "")) || MODEL_KINDS[2];
  const short = (name) => String(name || "").replace(/-GGUF$/i, "");
  // What does the work inside a tool. Most tools are plain code on this machine; a few call another local model.
  const ENGINE = {
    describe_photo: ["👁️", "vision model"], read_photo_text: ["🔤", "OCR on the CPU"],
    photo_to_document: ["🔤", "OCR on the CPU"], blur_faces_in_photo: ["🙂", "face detector"],
    check_email: ["🛡️", "injection classifier"], check_text_for_injection: ["🛡️", "injection classifier"],
    scan_inbox: ["🛡️", "injection classifier"], classify_item: ["💬", "chat model"], process_inbox: ["💬", "chat model"],
    translate: ["💬", "chat model"], explain_simply: ["💬", "chat model"], summarize: ["💬", "chat model"],
    rewrite: ["💬", "chat model"],
  };
  const engine = (tool) => ENGINE[tool] || ["⚙️", "code, no model"];

  let tools = [];          // [{name, group, description}]
  let byGroup = {};        // group -> [tool names]
  let runs = [];           // recorded runs
  let models = [];         // router candidates
  const used = new Set();  // tools used in this show
  let playing = false;
  let token = 0;           // bumped to cancel a running animation
  const speed = () => Number($("speed").value) || 1;
  const wait = (ms, my) => sleep(reduced ? 0 : ms * speed()).then(() => { if (my !== token) throw new Error("cancelled"); });

  async function getJSON(url, opts) {
    const r = await fetch(url, opts);
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || body.detail || `${r.status}`);
    return body;
  }

  // ---------- wires ----------
  // Each wire joins the right edge of one node to the left edge of the next. Kept as a list and redrawn whenever the
  // layout moves, so they follow resizes and panels opening.
  let wires = [];
  let frame = 0;
  // A wire runs from a's right edge to b's left edge; a "drop" wire (drop = how far out, in px) runs down the left side
  // of one column, from the agent or the router to a model below it.
  function wire(a, b, cls = "on", drop = 0) {
    if (a && b) wires.push({ a, b, cls, drop, born: performance.now() });
    redraw();
    if (cls === "on" && !reduced) setTimeout(redraw, 700);  // once drawn in, it gets its light
  }
  function redraw() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(drawWires);
  }
  function drawWires() {
    const svg = $("wires");
    if (getComputedStyle(svg).display === "none") return svg.replaceChildren();
    const m = $("map").getBoundingClientRect();
    const now = performance.now();
    const paths = [], extras = [];
    for (const w of wires) {
      if (!w.a.isConnected || !w.b.isConnected) continue;
      const a = w.a.getBoundingClientRect(), b = w.b.getBoundingClientRect();
      const y1 = a.top + a.height / 2 - m.top, y2 = b.top + b.height / 2 - m.top;
      let d;
      if (w.drop) {
        const x1 = a.left - m.left, x2 = b.left - m.left, out = Math.min(x1, x2) - w.drop;
        d = `M${x1},${y1} C${out},${y1} ${out},${y2} ${x2},${y2}`;
      } else {
        const x1 = a.right - m.left, x2 = b.left - m.left, dx = Math.max(28, (x2 - x1) / 2);
        d = `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
      }
      const p = s("path", { d, class: `wire ${w.cls}` });
      p.style.animationDelay = `${-(now - w.born)}ms`; // a redraw continues the draw-in where it was
      paths.push([p, w, d]);
    }
    svg.replaceChildren(...paths.map(([p]) => p));
    for (const [p, w, d] of paths) {
      if (w.cls !== "on") continue;
      const len = p.getTotalLength();
      p.style.setProperty("--len", len);
      if (!reduced && now - w.born > 650) {  // once drawn, a light runs along it
        const c = s("circle", { r: 3.5, class: "spark" });
        c.append(s("animateMotion", { dur: "1.6s", repeatCount: "indefinite", path: d }));
        extras.push(c);
      }
    }
    svg.append(...extras);
  }

  // ---------- static parts ----------
  function drawModels() {
    $("models").replaceChildren(...models.map((m) => {
      const [, ic, label] = kind(m);
      return h("div", { class: "node", "data-model": m, title: m },
        h("span", { class: "ic" }, ic), h("span", { class: "nm" }, label), h("span", { class: "sub" }, short(m)));
    }));
  }
  function drawGroups() {
    $("groups").replaceChildren(...Object.keys(byGroup).map((g, i) => {
      const [ic, label] = group(g);
      const n = h("div", { class: "node", "data-group": g, tabindex: 0, role: "button", style: `--i:${i}`,
        title: `Open ${label}: ${byGroup[g].length} tools`, onclick: () => peek(g) },
      h("span", { class: "ic" }, ic), h("span", { class: "nm" }, label),
      h("span", { class: "sub num" }, `${byGroup[g].length} tools`));
      n.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); peek(g); } });
      return n;
    }));
    $("groups-n").textContent = `· ${Object.keys(byGroup).length}`;
  }
  function drawWall() {
    $("wall").replaceChildren(...Object.entries(byGroup).map(([g, names]) => {
      const [ic, label] = group(g);
      return h("div", { class: "g" }, h("b", {}, `${ic} ${label}`),
        h("div", { class: "chips" }, names.map((n) => h("span", { class: used.has(n) ? "chip on" : "chip", "data-wall": n }, n))));
    }));
    $("wall-total").textContent = tools.length;
    countWall();
  }
  function countWall() {
    const n = [...used].filter((t) => groupOf(t)).length;
    $("wall-used").textContent = n;
    $("meter").style.width = tools.length ? `${(100 * n) / tools.length}%` : "0";
  }
  const groupOf = (tool) => (tools.find((t) => t.name === tool) || {}).group;
  function markUsed(tool) {
    used.add(tool);
    document.querySelectorAll(`[data-wall="${CSS.escape(tool)}"]`).forEach((c) => c.classList.add("on"));
    countWall();
  }
  function drawRuns() {
    $("runs").replaceChildren(
      h("option", { value: "" }, runs.length ? `Recorded requests (${runs.length})` : "No recording yet"),
      ...runs.map((r, i) => h("option", { value: i }, `${i + 1}. ${r.prompt}`)));
  }

  // ---------- the trail ----------
  function crumb(ic, text, cls = "") {
    const t = $("trail");
    if (t.children.length) t.append(h("span", { class: "sep", "aria-hidden": "true" }, "›"));
    const c = h("span", { class: `crumb ${cls}` }, ic ? h("span", { class: "ic" }, ic) : null, text);
    t.append(c);
    return c;
  }

  // ---------- one request ----------
  const nodeOf = (sel) => document.querySelector(sel);
  const modelNode = (m) => nodeOf(`#models [data-model="${CSS.escape(m)}"]`);
  const groupNode = (g) => nodeOf(`#groups [data-group="${CSS.escape(g)}"]`);

  function reset(prompt) {
    wires = [];
    redraw();
    document.querySelectorAll(".node").forEach((n) => { n.classList.remove("on", "off", "peek"); n.querySelectorAll(".tag").forEach((t) => t.remove()); });
    $("groups").classList.remove("thinking");
    $("trail").replaceChildren();
    $("rule").textContent = "picks a model per request";
    agentCrumb = null;
    $("gaia").querySelector(".ic").textContent = "🤖";
    $("gaia-name").textContent = "AMD GAIA agent";
    $("gaia-sub").textContent = GAIA_SUB;
    $("tools-n").textContent = "";
    $("drill").replaceChildren();
    $("answer").replaceChildren(h("span", { class: "hint" }, "Runs on this machine. Nothing goes to the cloud."));
    $("calls").replaceChildren();
    $("trace").hidden = true;
    $("prompt-text").textContent = prompt;
    if (prompt) crumb("", `“${prompt}”`, "q");
  }
  const tag = (node, text, alt) => node?.append(h("span", { class: alt ? "tag alt" : "tag" }, text));
  function ensureModel(m) {
    if (m && !models.includes(m)) { models.push(m); drawModels(); }
  }

  async function stageModel(run, my) {
    const pick = run.router && run.router.model;
    const agent = run.model;
    ensureModel(pick);
    ensureModel(agent);
    // 1. the agent takes the request
    $("gaia").classList.add("on");
    wire($("prompt-node"), $("gaia"));
    agentCrumb = crumb("", "");
    nameAgent(run);
    await wait(500, my);
    // 2. Lemonade serves the agent's model; its router shows which model it would pick for this request
    document.querySelectorAll("#models .node").forEach((n) => {
      const on = n.dataset.model === pick || n.dataset.model === agent;
      n.classList.toggle("on", on);
      n.classList.toggle("off", !on);
    });
    if (agent) {
      tag(modelNode(agent), agent === pick ? "runs the agent · router pick" : "runs the agent", true);
      wire($("gaia"), modelNode(agent), "on", 34);
      crumb(kind(agent)[1], `${short(agent)}${run.device ? ` · ${run.device}` : ""}`);
      await wait(450, my);
    }
    const rule = pick ? run.router.rule || "default" : "";
    $("rule").textContent = pick ? `rule: ${rule}` : (run.router && run.router.error) || "not asked";
    if (pick) {
      $("router").classList.add("on");
      wire($("prompt-node"), $("router"));
      await wait(400, my);
      if (pick !== agent) tag(modelNode(pick), "router pick");
      wire($("router"), modelNode(pick), "on", 20);
      if (pick !== agent) crumb("🔀", `router: ${kind(pick)[2]} · ${short(pick)}`);
    }
    await wait(500, my);
  }
  // AMD GAIA, or the plain tool loop when GAIA is off: as the run reports it, never assumed.
  const BACKEND = { gaia: ["🤖", "AMD GAIA agent"], openai: ["🔁", "tool loop (GAIA off)"], "": ["🤖", "agent"] };
  let agentCrumb = null;
  function nameAgent(run) {
    const [bic, bname] = BACKEND[run.backend] || BACKEND[""];
    $("gaia").querySelector(".ic").textContent = bic;
    $("gaia-name").textContent = bname;
    $("gaia-sub").textContent = run.model ? `on ${short(run.model)}${run.device ? ` · ${run.device}` : ""}` : GAIA_SUB;
    agentCrumb?.replaceChildren(h("span", { class: "ic" }, bic), bname);
  }
  const GAIA_SUB = "picks the skill groups and tools";

  function think(from) {
    $("groups").classList.add("thinking");
    for (const n of document.querySelectorAll("#groups .node")) wire(from, n, "thinking");
  }
  function stopThinking() {
    $("groups").classList.remove("thinking");
    wires = wires.filter((w) => w.cls !== "thinking");
    redraw();
  }

  async function stageGroups(run, my) {
    const from = $("gaia");
    stopThinking();
    const picked = run.groups || [];
    document.querySelectorAll("#groups .node").forEach((n) => n.classList.toggle("off", !picked.includes(n.dataset.group)));
    for (const [i, g] of picked.entries()) {
      const n = groupNode(g);
      if (!n) continue;
      n.classList.remove("off");
      n.classList.add("on");
      tag(n, `${i + 1}`);
      wire(from, n);
      await wait(420, my);
    }
    if (picked.length) crumb("", picked.map((g) => group(g).join(" ")).join(" + "));
    const left = picked.reduce((sum, g) => sum + (byGroup[g] || []).length, 0);
    $("tools-n").textContent = picked.length ? `· ${left} of ${tools.length}` : "";
    await wait(400, my);
  }

  async function stageTools(run, my) {
    const steps = run.steps || [];
    const shown = [...(run.groups || [])];
    for (const st of steps) {
      const g = st.group || groupOf(st.tool) || "other";
      if (!shown.includes(g)) shown.push(g);  // a core tool outside the picked groups
    }
    const panels = {};
    for (const g of shown) {
      const [ic, label] = group(g);
      const panel = h("div", { class: "gpanel", "data-panel": g },
        h("h3", {}, h("span", { class: "ic" }, ic), label, h("span", { class: "n num" }, `${(byGroup[g] || []).length} tools`)),
        h("ol", { class: "called" }),
        h("div", { class: "chips" }, (byGroup[g] || []).map((n) => h("span", { class: "chip", "data-tool": n }, n))));
      panels[g] = panel;
      $("drill").append(panel);
      const gn = groupNode(g);
      if (gn && !gn.classList.contains("on")) { gn.classList.remove("off"); gn.classList.add("on"); }
      await wait(220, my);
    }
    for (const [i, st] of steps.entries()) {
      const g = st.group || groupOf(st.tool) || "other";
      const panel = panels[g];
      panel.querySelectorAll(`[data-tool="${CSS.escape(st.tool)}"]`).forEach((c) => c.classList.add("on"));
      const [eic, elabel] = engine(st.tool);
      const row = h("li", {}, h("span", { class: "k num" }, i + 1), h("span", { class: "t" }, st.tool),
        h("span", { class: "e" }, `${eic} ${elabel}`));
      panel.querySelector(".called").append(row);
      wire(groupNode(g), row);
      if (elabel === "vision model") {  // the tool itself calls another local model
        const vision = models.find((m) => kind(m)[2] === "Vision");
        const vn = vision && modelNode(vision);
        if (vn) {
          vn.classList.remove("off");
          vn.classList.add("on");
          if (!vn.querySelector(".tag")) tag(vn, `used by ${st.tool}`);
          wire(vn, row, "on");
        }
      }
      $("calls").append(h("li", {}, h("span", { class: "k num" }, i + 1),
        h("span", {}, h("span", { class: "t" }, st.tool), " ", h("span", { class: "a" }, `${eic} ${elabel}`)),
        h("span", { class: "a" }, argText(st.args)), h("span", { class: "r" }, cleanResult(st.result))));
      $("trace").hidden = false;
      markUsed(st.tool);
      await wait(650, my);
    }
    const names = [...new Set(steps.map((st) => st.tool))];
    if (names.length) crumb("🔧", names.length > 3 ? `${names.slice(0, 3).join(", ")} +${names.length - 3}` : names.join(", "));
  }
  const argText = (args) => {
    const t = Object.entries(args || {}).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ");
    return `(${t.length > 160 ? `${t.slice(0, 160)}…` : t})`;
  };
  const cleanResult = (r) => String(r || "").replace(/<<\/?untrusted[^>]*>>/g, "").trim().slice(0, 420);

  async function stageAnswer(run, my) {
    const box = $("answer");
    const secs = run.ms ? Math.round(run.ms / 1000) : null;
    const n = new Set((run.steps || []).map((st) => st.tool)).size;
    box.replaceChildren(
      h("div", { class: "text" }, run.error ? `Did not finish: ${run.error}` : run.answer || "(no answer)"),
      h("div", { class: "facts" },
        run.needsApproval ? h("a", { class: "badge", href: "homebase.html" }, "Review approval in Hand Picked") : null,
        run.model ? h("span", { class: "badge" }, `${short(run.model)}${run.device ? ` · ${run.device}` : ""}`) : null,
        h("span", { class: "badge num" }, `${n} tool${n === 1 ? "" : "s"}`),
        secs != null ? h("span", { class: "badge num" }, `${secs} s`) : null));
    box.classList.add("on");
    const rows = [...document.querySelectorAll("#drill .called li")];
    if (rows.length) rows.forEach((r) => wire(r, box));
    else wire($("gaia"), box);
    crumb(run.error ? "⚠️" : "✅", run.error ? "did not finish" : `answer${secs != null ? ` in ${secs} s` : ""}`);
    await wait(900, my);
  }

  async function show(run, i) {
    const my = ++token;
    $("runs").value = i == null ? "" : String(i);
    reset(run.prompt);
    try {
      await stageModel(run, my);
      think($("gaia"));
      await wait(900, my);
      await stageGroups(run, my);
      await stageTools(run, my);
      await stageAnswer(run, my);
      return true;
    } catch {
      return false; // another request took over
    }
  }

  // ---------- open one group (drill-down without a request) ----------
  function peek(g) {
    stopPlay();
    token++;
    reset("");
    $("prompt-text").textContent = "Pick a recorded request or ask your own.";
    const [ic, label] = group(g);
    crumb(ic, label);
    crumb("🔧", `${(byGroup[g] || []).length} tools`);
    document.querySelectorAll("#groups .node").forEach((n) => n.classList.toggle("peek", n.dataset.group === g));
    const list = h("ul", { class: "peek-list" }, (byGroup[g] || []).map((name) => {
      const t = tools.find((x) => x.name === name) || {};
      const [eic, elabel] = engine(name);
      return h("li", { title: elabel }, h("span", {}, eic), h("span", { class: "t" }, name), h("span", {}, t.description || ""));
    }));
    const head = h("h3", {}, h("span", { class: "ic" }, ic), label, h("span", { class: "n num" }, `${(byGroup[g] || []).length} tools`));
    $("drill").replaceChildren(h("div", { class: "gpanel" }, head, list));
    $("tools-n").textContent = `· ${label}`;
    wire(groupNode(g), head);
  }

  // ---------- replay ----------
  const current = () => ($("runs").value === "" ? -1 : Number($("runs").value));
  function go(i) {
    if (!runs.length) return;
    stopPlay();
    const j = (i + runs.length) % runs.length;
    show(runs[j], j);
  }
  async function playAll() {
    if (!runs.length) return;
    playing = true;
    $("play").hidden = true;
    $("stop").hidden = false;
    let i = current() + 1;
    if (i >= runs.length) i = 0;
    for (; playing && i < runs.length; i++) {
      if (!(await show(runs[i], i))) break;
      await sleep(reduced ? 0 : 1800 * speed());
    }
    stopPlay();
  }
  function stopPlay() {
    playing = false;
    $("play").hidden = false;
    $("stop").hidden = true;
  }

  // ---------- live ----------
  async function live(prompt) {
    if ($("ask-btn").disabled) return;
    stopPlay();
    const my = ++token;
    $("runs").value = "";
    reset(prompt);
    $("ask-btn").disabled = true;
    try {
      const router = await getJSON("/api/router/explain", {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ prompt }),
      }).catch((e) => ({ error: `router: ${e.message}` }));
      const agent = models.find((m) => kind(m)[2] === "Everyday") || router.model;
      await stageModel({ router, model: agent }, my);
      think($("gaia"));
      $("tools-n").textContent = "· the agent is choosing…";
      const t0 = performance.now();
      const r = await getJSON("/api/miso/run", {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ input: prompt }),
      });
      if (my !== token) return;
      const steps = (r.data || {}).steps || [];
      const route = steps.find((st) => st.tool === "route") || {};
      const run = {
        prompt, router, groups: route.groups || [], model: r.model, device: r.device, answer: r.text,
        backend: (r.data || {}).backend || "", ms: Math.round(performance.now() - t0),
        needsApproval: Boolean(r.data?.approvals?.length),
        steps: steps.filter((st) => st.tool !== "route").map((st) => ({ ...st, group: groupOf(st.tool) })),
      };
      nameAgent(run);
      await stageGroups(run, my);
      await stageTools(run, my);
      await stageAnswer(run, my);
    } catch (e) {
      if (e.message !== "cancelled") {
        stopThinking();
        $("answer").replaceChildren(h("div", { class: "text" }, `Could not route it: ${e.message}`));
      }
    } finally {
      $("ask-btn").disabled = false;
    }
  }

  // ---------- start ----------
  async function init() {
    try {
      tools = (await getJSON("/api/homebase/tools")).tools || [];
    } catch (e) {
      $("prompt-text").textContent = `Hand Picked is not running here: ${e.message}`;
      return;
    }
    byGroup = {};
    for (const t of tools) (byGroup[t.group] ||= []).push(t.name);
    try {
      const st = await getJSON("/api/router");
      models = [...(((st.policy || {}).routing || {}).candidates || [])];
    } catch { models = []; }
    try {
      const rec = await getJSON("/api/homebase/recording");
      runs = rec.runs || [];
      const covered = new Set(runs.flatMap((r) => (r.steps || []).map((st) => st.tool)));
      $("rec-meta").textContent = runs.length
        ? `${runs.length} requests recorded${rec.recorded ? ` ${rec.recorded.slice(0, 16).replace("T", " ")}` : ""}, ${covered.size} tools called`
        : "no recording yet";
    } catch {
      $("rec-meta").textContent = "no recording yet";
    }
    drawModels();
    drawGroups();
    drawWall();
    drawRuns();
    document.querySelector(".rec").hidden = !runs.length;
    new ResizeObserver(redraw).observe($("map"));
    $("map").addEventListener("transitionend", redraw);
    addEventListener("resize", redraw);
    $("runs").addEventListener("change", () => { if (current() >= 0) go(current()); });
    $("prev").addEventListener("click", () => go(current() - 1));
    $("next").addEventListener("click", () => go(current() + 1));
    $("play").addEventListener("click", playAll);
    $("stop").addEventListener("click", () => { stopPlay(); token++; });
    $("ask").addEventListener("submit", (e) => {
      e.preventDefault();
      const q = $("q").value.trim();
      if (q) live(q);
    });
    addEventListener("keydown", (e) => {  // presenting: ← → step through the recording
      if (e.target.closest("input, select, textarea, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "ArrowRight") go(current() + 1);
      else if (e.key === "ArrowLeft") go(current() - 1);
    });
    const start = new URL(location.href).searchParams;
    let misoRun;
    try {
      misoRun = JSON.parse(sessionStorage.getItem("miso.routing"));
      sessionStorage.removeItem("miso.routing");
    } catch { /* The routing page can run without session storage. */ }
    if (misoRun && Array.isArray(misoRun.steps)) {
      misoRun.steps = misoRun.steps.map((step) => ({ tool: step.tool, group: groupOf(step.tool) }));
      show(misoRun);
    } else if (start.has("play")) playAll();
    else if (start.has("run")) go(Number(start.get("run")) - 1);
    window.kitPalette?.provide(() => [
      { title: "▶ Play the routing demo", hint: "100 recorded requests, every tool", run: playAll },
    ]);
  }
  init();
})();
