// Hand Picked: how one request was routed (model, skill groups, tool calls), shown four ways side by side so the
// team can pick the one to keep: A flow, B steps, C map of all groups, D in short. Line icons only (currentColor).
// Data: a recorded run (/api/homebase/recording) or the last question asked on this page (window.HPRouter.show).
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";

  // One line-icon set (24×24, stroke = currentColor), drawn for this page.
  const PATHS = {
    request: "M4 5h16v11H9l-5 4z",
    model: "M12 3l9 5-9 5-9-5z M3 13l9 5 9-5",
    groups: "M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z",
    tools: "M14.5 5.5a4 4 0 0 0-5 5L4 16l4 4 5.5-5.5a4 4 0 0 0 5-5l-3 3-3-3z",
    answer: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M8 12l3 3 5-6",
    calendar: "M4 6h16v14H4z M4 10h16 M8 3v4 M16 3v4",
    car: "M3 16v-4l2-5h14l2 5v4z M5 16v2 M19 16v2 M7 13h.01 M17 13h.01",
    documents: "M6 3h8l4 4v14H6z M14 3v4h4 M9 13h6 M9 17h6",
    email: "M3 5h18v14H3z M3 7l9 6 9-6",
    forms: "M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h4",
    health: "M12 20s-7-4.5-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.5-7 10-7 10z",
    home: "M3 11l9-7 9 7 M5 10v10h14V10",
    intake: "M3 13h5l2 3h4l2-3h5 M5 13l2-8h10l2 8v6H5z",
    language: "M4 5h9 M8.5 3v2 M6 5c1 4 3.5 6.5 6 7.5 M11 5c-1 4-3.5 6.5-6 7.5 M13 21l4-9 4 9 M14.5 18h5",
    money: "M3 6h18v12H3z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
    notes: "M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h5",
    people: "M9 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M3 20c0-3 2.7-5 6-5s6 2 6 5 M16 6.5a2.5 2.5 0 1 1 0 5 M17 15c2.4.4 4 2.2 4 5",
    photos: "M3 5h18v14H3z M9 8a2 2 0 1 0 0 4 2 2 0 0 0 0-4z M21 16l-5-5-8 8",
    prefs: "M4 7h16 M4 17h16 M9 5v4 M15 15v4",
    security: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
    shopping: "M5 8h14l-1 13H6z M9 8V6a3 3 0 0 1 6 0v2",
    tasks: "M4 4h16v16H4z M8 12l3 3 5-6",
    travel: "M4 8h16v12H4z M9 8V5h6v3 M4 13h16",
    other: "M12 8v8 M8 12h8",
  };
  const GROUPS = ["calendar", "car", "documents", "email", "forms", "health", "home", "intake", "language", "money",
    "notes", "people", "photos", "prefs", "security", "shopping", "tasks", "travel"];
  const LABEL = { prefs: "Preferences" };
  const label = (g) => LABEL[g] || (g ? g[0].toUpperCase() + g.slice(1) : "Other");

  function icon(name, size = 18) {
    const svg = document.createElementNS(SVG, "svg");
    for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: size, height: size, fill: "none",
      stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round",
      "aria-hidden": "true", class: "ri" })) svg.setAttribute(k, v);
    const p = document.createElementNS(SVG, "path");
    p.setAttribute("d", PATHS[name] || PATHS.other);
    svg.append(p);
    return svg;
  }
  function node(tag, attrs = {}, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v; else n.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids.flat()) if (k != null && k !== false) n.append(k instanceof Node ? k : String(k));
    return n;
  }

  // Why the model was picked, in a few words (rule ids from the profile's router: block).
  const WHY = {
    "photos-to-vision": ["A photo is attached", "the vision model reads pictures"],
    "medical-to-medgemma": ["A health question", "the medical model knows health"],
    "hard-to-reasoning": ["Needs careful thinking", "the reasoning model takes its time"],
    default: ["An everyday request", "the everyday model is fast and enough"],
  };
  function why(run) {
    if (!run.rule) return "Fixed model: the router was not asked.";
    const [what, because] = WHY[run.rule] || [`Rule ${run.rule}`, "the router matched it"];
    return `${what}, so ${because}.`;
  }
  const shortModel = (m) => String(m || "unknown").replace(/-GGUF$/i, "").replace(/-Instruct-\d+$/i, "");
  const dur = (ms) => !ms ? "" : ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60000)} min ${Math.round(ms % 60000 / 1000)} s`;
  const clip = (s, n) => { s = String(s ?? "").replace(/\s+/g, " ").trim(); return s.length > n ? `${s.slice(0, n - 1)}…` : s; };
  const toolSteps = (run) => (run.steps || []).filter((s) => s.tool && s.tool !== "route");

  // A: the route as five stages left to right.
  function viewFlow(run) {
    const steps = toolSteps(run);
    const stage = (ic, name, value, extra) => node("li", { class: "stage" },
      node("span", { class: "stage-ic" }, icon(ic, 20)),
      node("span", { class: "meta" }, name),
      node("span", { class: "stage-v" }, value), extra || null);
    return node("ol", { class: "rv-flow" },
      stage("request", "Request", clip(run.prompt, 60)),
      stage("model", "Model", shortModel(run.model), node("span", { class: "meta" }, why(run))),
      stage("groups", "Groups", `${(run.groups || []).length} of ${GROUPS.length}`,
        node("span", { class: "chips" }, (run.groups || []).map((g) => node("span", { class: "gchip", title: label(g) }, icon(g, 16), label(g))))),
      stage("tools", "Tools", `${steps.length} call${steps.length === 1 ? "" : "s"}`,
        node("span", { class: "meta" }, steps.map((s) => s.tool).join(", "))),
      stage("answer", "Answer", dur(run.ms) || "done"));
  }

  // B: every tool call in order, with what it gave back.
  function viewSteps(run) {
    const steps = toolSteps(run);
    if (!steps.length) return node("p", { class: "empty" }, "No tool was called.");
    return node("ol", { class: "rv-steps" }, steps.map((s, i) => node("li", {},
      node("span", { class: "n num" }, i + 1),
      node("span", { class: "stage-ic" }, icon(s.group || "other", 18)),
      node("div", {},
        node("div", { class: "rv-tool" }, s.tool, node("span", { class: "meta" }, ` · ${label(s.group)}`)),
        node("div", { class: "meta wrapall" }, clip(s.result, 110))))));
  }

  // C: all 18 groups; the picked ones stand out with their number of calls.
  function viewMap(run) {
    const picked = new Set(run.groups || []);
    const calls = {};
    for (const s of toolSteps(run)) calls[s.group] = (calls[s.group] || 0) + 1;
    return node("ul", { class: "rv-map" }, GROUPS.map((g) => node("li", { class: picked.has(g) ? "on" : "" },
      icon(g, 20), node("span", {}, label(g)),
      picked.has(g) ? node("span", { class: "meta num" }, `${calls[g] || 0} call${calls[g] === 1 ? "" : "s"}`) : null)));
  }

  // D: three short sentences.
  function viewShort(run) {
    const steps = toolSteps(run);
    const where = (run.groups || []).map(label).join(", ") || "no group";
    return node("dl", { class: "rv-short" },
      node("dt", {}, icon("model", 18), "Model"), node("dd", {}, node("b", {}, shortModel(run.model)), node("br"), why(run)),
      node("dt", {}, icon("groups", 18), "Looked in"), node("dd", {}, where),
      node("dt", {}, icon("tools", 18), "Did"), node("dd", {}, `${steps.length} tool call${steps.length === 1 ? "" : "s"}`,
        run.ms ? ` in ${dur(run.ms)}` : "", run.device ? ` on the ${run.device}` : "", ", nothing sent to the cloud"));
  }

  const VIEWS = [["A", "Flow", viewFlow], ["B", "Steps", viewSteps], ["C", "Map", viewMap], ["D", "In short", viewShort]];
  let runs = [];   // [{label, run}]

  // The request with the words the models picked up underlined, each with its score (POST /api/router/keywords).
  const KW_KIND = { rule: "router rule", topic: "router topic", group: "skill group" };
  const kwCache = new Map();
  const cleanWord = (w) => { w = w.toLowerCase().replace(/^['-]+|['-]+$/g, ""); return w.endsWith("'s") ? w.slice(0, -2) : w; };
  function keywordsFor(run) {
    const key = JSON.stringify([run.prompt, run.rule || null, run.groups || null]);
    if (!kwCache.has(key)) {
      kwCache.set(key, fetch("/api/router/keywords", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: run.prompt, rule: run.rule || null, groups: run.groups?.length ? run.groups : null }),
      }).then((r) => (r.ok ? r.json() : { words: [] })).catch(() => ({ words: [] })));
    }
    return kwCache.get(key);
  }
  async function renderWords(run) {
    const box = $("router-words");
    if (!box) return;
    box.replaceChildren(String(run.prompt || ""));
    const { words = [] } = await keywordsFor(run);
    if (current !== run) return;
    const hit = new Map(words.map((w) => [w.word, w]));
    const parts = String(run.prompt || "").split(/([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'-]*)/);
    box.replaceChildren(...parts.map((p) => {
      const w = hit.get(cleanWord(p));
      if (!w) return p;
      const name = w.kind === "group" ? label(w.label) : w.label;
      const why = `${name} (${KW_KIND[w.kind] || w.kind}) · ${w.score.toFixed(2)}`;
      return [node("span", { class: "kw", title: why }, p),
        node("sup", { class: "kw-score num", "aria-label": `score ${w.score.toFixed(2)}` }, w.score.toFixed(2))];
    }).flat());
    if (!words.length) box.append(node("span", { class: "meta" }, "  · no word stood out"));
  }
  let current = null;

  function render(run) {
    const box = $("router-views");
    if (!box) return;
    current = run;
    renderWords(run);
    box.replaceChildren(...VIEWS.map(([key, name, fn]) => node("section", { class: "rv card", "aria-label": `View ${key}: ${name}` },
      node("h3", {}, node("span", { class: "rv-key num" }, key), name), fn(run))));
  }

  function fillPicker(selectIndex) {
    const sel = $("router-run");
    sel.replaceChildren(...runs.map((r, i) => node("option", { value: i }, r.label)));
    sel.disabled = !runs.length;
    if (runs.length) { sel.value = String(selectIndex ?? 0); render(runs[Number(sel.value)].run); }
    else $("router-views").replaceChildren(node("p", { class: "empty" }, "Ask a question above to see how it is routed."));
  }

  // From a recorded run or a live /run response.
  function normalize(r, prompt, explain) {
    const data = r.data || {};
    const route = r.route || r.router || explain || {};
    return {
      prompt: prompt ?? r.prompt, model: r.model || route.model, rule: route.rule || (route.model ? "default" : ""),
      device: r.device, ms: r.ms, groups: r.groups || data.groups || [], steps: r.steps || data.steps || [],
    };
  }

  async function load() {
    try {
      const rec = await fetch("/api/homebase/recording").then((x) => x.json());
      runs = (rec.runs || []).map((r) => ({ label: `Example: ${clip(r.prompt, 70)}`, run: normalize(r) }));
    } catch { runs = []; }
    fillPicker(0);
  }

  window.HPRouter = {
    // Called by homebase.js after a live answer; explain is /api/router/explain's answer or null.
    show(response, prompt, explain) {
      runs.unshift({ label: `Your question: ${clip(prompt, 60)}`, run: normalize(response, prompt, explain) });
      fillPicker(0);
    },
  };

  document.addEventListener("DOMContentLoaded", () => {
    if (!$("router-run")) return;
    $("router-run").addEventListener("change", (e) => render(runs[Number(e.target.value)].run));
    load();
  });
})();
