// Diagrams and math in answers, drawn in this browser from web/vendor/diagrams (fetched by setup:
// scripts/fetch_vendor.py diagrams). Nothing is loaded until an answer needs it.
//   ```mermaid … ```        -> a diagram under the answer (mermaid, securityLevel "strict": labels can't carry HTML
//                              or links, the SVG is sanitised by mermaid's DOMPurify), with ⬇ SVG and the source
//   $$…$$  \[…\]  \(…\)      -> formulas in the answer text (KaTeX, trust off: no \href, \url or HTML from the model)
//   $…$                     -> a formula only when it looks like math ($ Q $, $x^2$, $\Delta T$), so "it costs $5
//                              or $10" stays text.
"use strict";

const KitDiagrams = (() => {
  const BASE = "vendor/diagrams/";
  const FENCE = /```mermaid[ \t]*\r?\n([\s\S]*?)```/gi;
  const MATH = /\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)/;
  // $…$ on one line counts as math only when it looks like math: a TeX command, ^ _ =, or one variable ($ Q $).
  // "$5 or $10" has none of these and stays text.
  const DOLLAR = /(^|[^$\\])\$(?!\$)([^$\n]{1,200}?)\$(?!\$)/g;
  const looksLikeMath = (s) => /[\\^_=]/.test(s) || /^\s*[A-Za-z]\s*$/.test(s);

  function inlineDollars(text) {
    return text.replace(DOLLAR, (all, before, inner) => (looksLikeMath(inner) ? `${before}\\(${inner.trim()}\\)` : all));
  }
  const loading = {};
  let count = 0;

  function load(file) {
    loading[file] ??= new Promise((resolve, reject) => {
      const tag = file.endsWith(".css")
        ? Object.assign(document.createElement("link"), { rel: "stylesheet", href: BASE + file })
        : Object.assign(document.createElement("script"), { src: BASE + file });
      tag.onload = resolve;
      tag.onerror = () => { delete loading[file]; reject(new Error(`${file} is missing: run setup (scripts/fetch_vendor.py diagrams)`)); };
      document.head.append(tag);
    });
    return loading[file];
  }

  function blocks(text) {
    return [...String(text || "").matchAll(FENCE)].map((m) => m[1].trim()).filter(Boolean);
  }

  function dark() {
    const t = document.documentElement.dataset.theme;
    return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  }

  async function mermaidReady() {
    await load("mermaid.min.js");
    window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark() ? "dark" : "default" });
    return window.mermaid;
  }

  function note(text) {
    const p = document.createElement("p");
    p.className = "muted hint";
    p.textContent = text;
    return p;
  }

  // Small models often write labels mermaid can't parse, like A[Add milk (optional)]: quote them ("…") and retry.
  function quoteLabels(source) {
    const quote = (open, close) => (all, id, label) =>
      /[()<>{}[\]|:;#&]/.test(label) ? `${id}${open}"${label}"${close}` : all;
    return source
      .replace(/(\b[\w-]+)\[(?![[("])([^\]"\n]+)\]/g, quote("[", "]")) // A[box (note)]
      .replace(/(\b[\w-]+)\{(?![{"])([^}"\n]+)\}/g, quote("{", "}")); // B{question (yes/no)?}
  }

  async function parseable(mermaid, source) {
    if (await mermaid.parse(source, { suppressErrors: true })) return source;
    const fixed = quoteLabels(source);
    if (fixed !== source && await mermaid.parse(fixed, { suppressErrors: true })) return fixed;
    await mermaid.parse(source); // throws with mermaid's own message
  }

  async function drawDiagram(source, into) {
    const fig = document.createElement("figure");
    fig.className = "diagram";
    into.append(fig);
    try {
      const mermaid = await mermaidReady();
      const { svg } = await mermaid.render(`kit-diagram-${++count}`, await parseable(mermaid, source));
      const holder = document.createElement("div");
      holder.className = "diagram-svg";
      holder.innerHTML = svg; // mermaid's own output in strict mode: sanitised SVG, no scripts or links
      const save = document.createElement("a");
      save.textContent = "⬇ SVG";
      save.className = "muted hint";
      save.download = "diagram.svg";
      save.href = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
      fig.append(holder, sourceDetails(source), save);
    } catch (e) {
      fig.append(note(`⚠ Could not draw this diagram: ${String(e.message || e).split("\n")[0]}`), sourceDetails(source, true));
    }
  }

  function sourceDetails(source, open = false) {
    const d = document.createElement("details");
    if (open) d.open = true;
    const s = document.createElement("summary");
    s.className = "muted hint";
    s.textContent = "Diagram source";
    const pre = document.createElement("pre");
    pre.textContent = source;
    d.append(s, pre);
    return d;
  }

  async function drawMath(answer) {
    if (answer.children.length) return; // only plain-text answers (the page sets textContent)
    const text = inlineDollars(answer.textContent);
    if (!MATH.test(text)) return;
    answer.textContent = text;
    try {
      await Promise.all([load("katex.min.css"), load("katex.min.js")]);
      await load("auto-render.min.js");
      window.renderMathInElement(answer, {
        delimiters: [
          { left: "$$", right: "$$", display: true },
          { left: "\\[", right: "\\]", display: true },
          { left: "\\(", right: "\\)", display: false },
        ],
        throwOnError: false, // a formula KaTeX can't read stays as its source, in red
        trust: false,
        strict: "ignore",
        ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code", "option"],
      });
    } catch { /* not set up: the formulas stay as text */ }
  }

  // answer: the element holding the answer text; data: where diagrams go (under the answer).
  function attach(answer, data, text) {
    const found = blocks(text);
    for (const source of found) drawDiagram(source, data);
    // The figure keeps the source (Diagram source), so the answer text points to it instead of repeating it.
    if (answer && found.length && !answer.children.length) {
      answer.textContent = answer.textContent.replace(FENCE, "📊 (diagram below)").trim();
    }
    if (answer) drawMath(answer);
  }

  return { attach, blocks, inlineDollars, quoteLabels };
})();
