// Hand Picked: today's briefing, what waits on you (approvals and inbox cards), the chat with its tool steps, what the
// agent made, the activity log, the tool wall and notifications. Every call goes to this machine's kit API; a route
// the server does not have yet (404/503) leaves its part of the page quiet instead of breaking the rest.
(() => {
  const APP = "homebase";
  const SESSION = "homebase";
  const POLL_MS = 60000;
  const TEXT_EXT = /\.(ics|eml|md|txt|vcf|csv|json|yaml|yml|html?)$/i;
  const IMAGE_EXT = /\.(png|jpe?g|gif|webp|svg)$/i;
  const used = new Set();
  const $ = (id) => document.getElementById(id);
  const store = (key, value) => {
    try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { return null; }
    return null;
  };

  function node(tag, attrs = {}, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "onclick") n.addEventListener("click", v);
      else if (k === "class") n.className = v;
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids.flat()) if (k != null && k !== false) n.append(k instanceof Node ? k : String(k));
    return n;
  }

  async function getJSON(url, opts) {
    const r = await fetch(url, opts);
    const body = await r.json().catch(() => ({}));
    if (!r.ok) {
      const e = new Error(body.error || body.detail || `${r.status} ${r.statusText}`);
      e.status = r.status;
      throw e;
    }
    return body;
  }
  const post = (url, data) => getJSON(url, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data ?? {}),
  });
  // A route that is not there yet (another part of the kit not merged, or an older server): say so quietly.
  const missing = (e) => e && (e.status === 404 || e.status === 503 || e.status === 405);
  // Lists arrive as an array or wrapped in an object ({approvals: [...]}); accept both.
  const listOf = (r, ...keys) => (Array.isArray(r) ? r : keys.map((k) => r && r[k]).find(Array.isArray) || []);

  // ---------- formatting ----------
  function toDate(v) {
    if (v == null || v === "") return null;
    if (typeof v === "number") return new Date(v < 1e12 ? v * 1000 : v);
    const d = new Date(v);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  const hhmm = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  function when(v) {
    const d = toDate(v);
    if (!d || typeof v === "string" && !/\d{4}-\d{2}-\d{2}/.test(v)) return v == null ? "" : String(v);
    const now = new Date();
    if (d.toDateString() === now.toDateString()) return hhmm(d);
    const days = (d - now) / 86400000;
    return d.toLocaleDateString([], days > -6 && days < 6 ? { weekday: "short" } : { day: "numeric", month: "short" });
  }
  function size(n) {
    if (!Number.isFinite(n)) return "";
    return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} kB` : `${(n / 1048576).toFixed(1)} MB`;
  }
  const short = (v, n = 160) => {
    const s = typeof v === "string" ? v : v == null ? "" : JSON.stringify(v);
    return s.replace(/\s+/g, " ").trim().slice(0, n) + (s.length > n ? "…" : "");
  };
  const sentence = (s) => (s ? s[0].toUpperCase() + s.slice(1).replace(/[_-]+/g, " ") : s);
  const localGreeting = () => {
    const h = new Date().getHours();
    return h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  };
  const empty = (text) => node("p", { class: "empty" }, text);
  function count(id, n, warn) {
    const b = $(id);
    b.hidden = !n;
    b.textContent = n;
    b.classList.toggle("warn", Boolean(warn && n));
  }

  // ---------- Today ----------
  async function loadBriefing() {
    $("date").textContent = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
    try {
      const b = await getJSON("/api/homebase/briefing");
      if (b.date) $("date").textContent = toDate(b.date)
        ? toDate(b.date).toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" }) : b.date;
      $("greeting").textContent = b.greeting || localGreeting();
      const summary = b.summary || "Nothing new since the last check.";
      $("summary").textContent = summary;
      $("summary").classList.remove("expanded");
      $("summary-toggle").hidden = summary.length < 260;
      $("summary-toggle").textContent = "Read full briefing";
      $("summary-toggle").setAttribute("aria-expanded", "false");
      const sections = (b.sections || []).filter((s) => s && (s.items || []).length);
      $("brief").replaceChildren(...sections.map((s) => {
        const items = s.items || [];
        const visible = items.slice(0, 2);
        const rest = items.slice(2);
        return node("section", {},
          node("h3", {}, s.title || "Today"),
          node("ul", {}, visible.map((it) => node("li", { class: it.priority === "high" ? "high" : null },
          node("span", { class: "when" }, when(it.when)),
          node("span", {}, node("span", { class: "text" }, it.text || ""),
            it.source ? node("span", { class: "src" }, ` · ${it.source}`) : null)))),
          rest.length || s.more ? node("details", { class: "brief-more" },
            node("summary", {}, `Show ${rest.length + (s.more || 0)} more`),
            rest.length ? node("ul", {}, rest.map((it) => node("li", { class: it.priority === "high" ? "high" : null },
              node("span", { class: "when" }, when(it.when)),
              node("span", {}, node("span", { class: "text" }, it.text || ""),
                it.source ? node("span", { class: "src" }, ` · ${it.source}`) : null)))) : null,
            s.more ? node("p", { class: "more" }, `${s.more} more items are in this section.`) : null) : null);
      }));
    } catch (e) {
      $("greeting").textContent = localGreeting();
      $("summary").textContent = missing(e)
        ? "Your briefing shows up here once this server has the briefing route. Ask below in the meantime."
        : `The briefing could not load: ${e.message || e}`;
      $("brief").replaceChildren();
    }
  }

  // ---------- Waiting on you: approvals, then inbox cards ----------
  let nApprovals = 0;
  let nCards = 0;
  const updateWaiting = () => {
    count("waiting-count", nApprovals + nCards, nApprovals > 0);
    const none = !nApprovals && !nCards;
    let note = $("waiting-empty");
    if (none && !note) $("panel-waiting").append(note = node("p", { class: "empty", id: "waiting-empty" }, "Nothing is waiting on you."));
    if (!none && note) note.remove();
  };

  function detail(label, value) {
    if (value == null || value === "" || (Array.isArray(value) && !value.length)) return [];
    const v = Array.isArray(value) ? value.join(", ") : typeof value === "object" ? JSON.stringify(value) : String(value);
    return [node("dt", {}, label), node("dd", {}, v)];
  }

  function approvalCard(a) {
    // needs_review: the action check found the request and the action don't match; it runs only with override
    const held = a.status === "needs_review";
    const out = node("div", { class: "out", "aria-live": "polite" },
      held ? `Held: ${(a.check && a.check.reason) || "this action does not match what you asked for"}. Look again before you approve.` : "");
    const yes = node("button", { type: "button" }, held ? "Approve anyway" : "Approve");
    const no = node("button", { type: "button", class: "secondary" }, "Decline");
    const card = node("article", { class: "card item", "data-id": a.id },
      node("div", { class: "head" }, node("span", { class: "title" }, a.summary || a.tool || "Waiting for your OK"),
        a.created ? node("span", { class: "meta" }, when(a.created)) : null),
      node("dl", {},
        detail("Action", a.tool),
        detail("Goes to", a.destination),
        detail("Recipients", a.recipients)),
      a.content ? node("pre", { class: "content" }, typeof a.content === "string" ? a.content : JSON.stringify(a.content, null, 2)) : null,
      node("div", { class: "acts" }, yes, no),
      out);
    const decide = async (approve) => {
      yes.disabled = no.disabled = true;
      card.classList.add("done"); // optimistic: the card dims at once, comes back if the server says no
      out.textContent = approve ? "Approved. Running…" : "Declined.";
      try {
        const r = await post(`/api/homebase/approvals/${encodeURIComponent(a.id)}`, approve && held ? { approve, override: true } : { approve });
        if (r && r.status === "needs_review") { loadApprovals(); return; } // the check held it: show it as held
        const said = r && (r.result ?? r.message ?? r.status);
        out.textContent = (approve ? "Approved" : "Declined") + (said ? ` · ${short(said, 300)}` : ".");
        nApprovals = Math.max(0, nApprovals - 1);
        updateWaiting();
        loadActivity();
        loadMade();
      } catch (e) {
        card.classList.remove("done");
        yes.disabled = no.disabled = false;
        out.textContent = `Not saved: ${e.message || e}`;
      }
    };
    yes.addEventListener("click", () => decide(true));
    no.addEventListener("click", () => decide(false));
    return card;
  }

  async function loadApprovals() {
    try {
      const all = listOf(await getJSON("/api/homebase/approvals"), "approvals", "items");
      const open = all.filter((a) => a && (!a.status || a.status === "pending" || a.status === "needs_review"));
      nApprovals = open.length;
      $("approvals").replaceChildren(...open.map(approvalCard));
    } catch (e) {
      nApprovals = 0;
      $("approvals").replaceChildren(...(missing(e) ? [] : [empty(`Approvals could not load: ${e.message || e}`)]));
    }
    updateWaiting();
  }

  function actionCard(c, trustEnabled) {
    const out = node("div", { class: "out" });
    const actions = (c.actions || []).map((a, index) => {
      const prompt = `Run ${a.tool} with ${JSON.stringify(a.args || {})}`;
      return node("button", {
        type: "button", class: "secondary", title: prompt,
        onclick: async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          out.textContent = `Running ${a.tool}…`;
          try {
            if (trustEnabled) {
              const action = await post(`/api/homebase/feed/${encodeURIComponent(c.id)}/actions/${index}`);
              out.textContent = action.result || action.status;
            } else {
              const { text, steps } = await run(prompt);
              out.replaceChildren(node("div", {}, rich(text)), stepsDetails(steps));
            }
            refreshAfterRun();
          } catch (e) {
            out.textContent = `${a.tool}: ${e.message || e}`;
            btn.disabled = false;
          }
        },
      }, a.label || a.tool);
    });
    return node("article", { class: "card item" },
      node("div", { class: "head" }, node("span", { class: "title" }, c.title || "(untitled)"),
        node("span", { class: "meta" }, [c.source, c.type].filter(Boolean).join(" · "))),
      c.summary ? node("div", { class: "wrapall" }, c.summary) : null,
      c.invalid_iban === true ? node("div", {}, node("strong", { class: "badge danger" }, "IBAN check failed. Payment blocked.")) : null,
      actions.length ? node("div", { class: "acts" }, actions) : null,
      out);
  }

  async function loadInboxTrust() {
    let status;
    try {
      status = await getJSON("/api/homebase/trust");
    } catch (e) {
      if (e.status === 404) return false;
      throw e;
    }
    $("inbox-trust").hidden = !status.enabled;
    if (!status.enabled) return false;
    const buckets = status.buckets || [];
    const body = $("inbox-trust-status");
    body.replaceChildren(node("p", { class: "empty" }, buckets.length
      ? "Unmeasured item types go to approval."
      : "No results match the current local classifier. Inbox actions go to approval."));
    if (buckets.length) {
      body.append(node("ul", {}, buckets.map((row) =>
        node("li", {}, `${sentence(row.type)} ${row.correct}/${row.total} · ${row.status === "trusted" ? "Can prepare locally" : "Needs your approval"}`))));
    }
    return true;
  }

  async function loadFeed() {
    try {
      const [response, trustEnabled] = await Promise.all([getJSON("/api/homebase/feed"), loadInboxTrust()]);
      const cards = listOf(response, "cards");
      nCards = cards.length;
      $("feed").replaceChildren(...cards.map((card) => actionCard(card, trustEnabled)));
    } catch (e) {
      nCards = 0;
      $("feed").replaceChildren(...(missing(e) ? [] : [empty(`Inbox cards could not load: ${e.message || e}`)]));
    }
    updateWaiting();
  }

  // ---------- Made: what the agent wrote into its sandbox ----------
  const madeUrl = (path) => `/api/homebase/made/${String(path).split("/").map(encodeURIComponent).join("/")}`;

  function madeItem(f) {
    const name = String(f.path || "").split("/").pop() || f.path;
    const url = madeUrl(f.path);
    const isImage = f.kind === "image" || IMAGE_EXT.test(f.path || "");
    const isText = !isImage && (f.kind === "text" || TEXT_EXT.test(f.path || ""));
    let preview = null;
    if (isImage) preview = node("img", { src: url, alt: name, loading: "lazy" });
    else if (isText) {
      const pre = node("pre", {}, "Loading…");
      preview = node("details", {}, node("summary", {}, "Show the text"), pre);
      preview.addEventListener("toggle", async () => {
        if (!preview.open || pre.dataset.loaded) return;
        try {
          const r = await fetch(url);
          if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
          const t = await r.text();
          pre.textContent = t.length > 6000 ? `${t.slice(0, 6000)}\n…` : t;
          pre.dataset.loaded = "1";
        } catch (e) { pre.textContent = `Could not open it: ${e.message || e}`; }
      });
    }
    return node("li", {},
      node("div", { class: "line" },
        node("span", { class: "name" }, name),
        node("span", { class: "meta num" }, [size(f.size), when(f.modified)].filter(Boolean).join(" · ")),
        node("a", { href: url, download: name, class: "meta" }, "Download")),
      f.path !== name ? node("span", { class: "meta wrapall" }, f.path) : null,
      preview);
  }

  async function loadMade() {
    try {
      const files = listOf(await getJSON("/api/homebase/made"), "files", "made");
      files.sort((a, b) => (toDate(b.modified)?.getTime() || 0) - (toDate(a.modified)?.getTime() || 0));
      count("made-count", files.length);
      $("made").replaceChildren(...(files.length ? files.map(madeItem)
        : [node("li", {}, empty("Nothing made yet. Ask for a reply draft, a calendar entry or a payment QR."))]));
    } catch (e) {
      count("made-count", 0);
      $("made").replaceChildren(node("li", {}, empty(missing(e) ? "Outputs show up here once this server lists them."
        : `Outputs could not load: ${e.message || e}`)));
    }
  }

  // ---------- Activity: every tool call, newest first ----------
  function riskBadge(risk) {
    if (!risk) return null;
    const r = String(risk).toLowerCase();
    const loud = /high|send|pay|external|delete|irreversible/.test(r);
    return node("span", { class: loud ? "badge warn" : "badge" }, sentence(r));
  }
  function statusBadge(status) {
    const s = String(status || "").toLowerCase();
    if (!s || /^(ok|done|success|succeeded|ran|approved)$/.test(s)) return null;
    if (/error|fail|blocked|denied/.test(s)) return node("span", { class: "badge danger" }, sentence(s));
    if (/pending|wait/.test(s)) return node("span", { class: "badge warn" }, "Waiting on you");
    return node("span", { class: "badge" }, sentence(s));
  }

  async function loadActivity() {
    try {
      const rows = listOf(await getJSON("/api/homebase/activity"), "events", "activity", "entries", "items");
      const sorted = rows.map((r, i) => [toDate(r.time)?.getTime() ?? i, r]).sort((a, b) => b[0] - a[0]).map(([, r]) => r);
      $("activity").replaceChildren(...(sorted.length ? sorted.slice(0, 150).map((r) => node("li", {},
        node("time", {}, when(r.time)),
        node("div", {},
          node("div", { class: "what" }, node("code", {}, r.tool || "?"), riskBadge(r.risk), statusBadge(r.status)),
          r.args && Object.keys(r.args).length ? node("div", { class: "meta wrapall" }, short(r.args, 140)) : null,
          r.result != null && r.result !== "" ? node("div", { class: "res" }, short(r.result, 200)) : null)))
        : [node("li", {}, empty("No tool calls yet."))]));
    } catch (e) {
      $("activity").replaceChildren(node("li", {}, empty(missing(e) ? "The log shows up here once this server keeps one."
        : `The log could not load: ${e.message || e}`)));
    }
  }

  // ---------- Tool wall ----------
  function updateCounter() {
    $("counter").textContent = `${used.size} tool${used.size === 1 ? "" : "s"} used · 0 bytes to the cloud`;
  }
  function light(steps) {
    document.querySelectorAll(".tool.now").forEach((t) => t.classList.remove("now"));
    for (const s of steps || []) {
      if (!s || !s.tool) continue;
      used.add(s.tool);
      const t = document.querySelector(`.tool[data-tool="${CSS.escape(s.tool)}"]`);
      if (t) t.classList.add("used", "now");
    }
    updateCounter();
  }

  async function loadTools() {
    try {
      const tools = listOf(await getJSON("/api/homebase/tools"), "tools");
      const groups = {};
      for (const t of tools) (groups[t.group || "other"] ||= []).push(t);
      const names = Object.keys(groups).sort();
      count("tools-count", tools.length);
      $("wall").replaceChildren(...(names.length ? [
        node("p", { class: "meta" }, `${tools.length} tools in ${names.length} groups. Each lights up when the agent uses it.`),
        ...names.map((g) => node("div", { class: "group" },
          node("h3", {}, sentence(g), " ", node("span", { class: "meta num" }, groups[g].length)),
          node("div", { class: "tools" }, groups[g].map((t) => node("span", {
            class: used.has(t.name) ? "tool used" : "tool", "data-tool": t.name, title: t.description || t.name }, t.name)))))]
        : [empty("No tools found in apps/homebase/skills.")]));
    } catch (e) {
      $("wall").replaceChildren(empty(`Tools could not load: ${e.message || e}`));
    }
  }

  // ---------- chat ----------
  // Answers come as light Markdown: **bold** becomes bold and "#" headings plain lines; built as text nodes, never HTML.
  function rich(text) {
    const parts = String(text).replace(/^#{1,6}\s+/gm, "").split(/\*\*(.+?)\*\*/s);
    return parts.map((p, i) => (i % 2 ? node("strong", {}, p) : p));
  }

  function stepsDetails(steps) {
    if (!steps || !steps.length) return null;
    return node("details", {},
      node("summary", {}, `${steps.length} tool step${steps.length === 1 ? "" : "s"}`),
      node("ol", {}, steps.map((s) => node("li", {},
        node("code", {}, `${s.tool}(${short(s.args || {}, 120)})`), " → ", short(s.result, 200)))));
  }

  async function run(input) {
    // Ask the router which model it picks (and why) beside the real run; the router view shows both.
    const explain = post("/api/router/explain", { prompt: input }).catch(() => null);
    const r = await post(`/api/apps/${APP}/run`, { input, tools: true, session: SESSION });
    const steps = (r.data && Array.isArray(r.data.steps)) ? r.data.steps : [];
    light(steps);
    window.HPRouter?.show(r, input, await explain);
    return { text: r.text || r.output || "", steps };
  }

  let asking = false;
  async function ask(input) {
    const a = node("div", { class: "a" }, "Working on it on this machine…");
    const turn = node("article", { class: "turn pending" }, node("p", { class: "q" }, input), a);
    $("thread").prepend(turn);
    $("ask-btn").disabled = asking = true;
    try {
      const { text, steps } = await run(input);
      turn.classList.remove("pending");
      a.replaceChildren(...(text ? rich(text) : ["(no answer)"]));
      const d = stepsDetails(steps);
      if (d) turn.append(d);
      refreshAfterRun();
    } catch (e) {
      turn.classList.replace("pending", "error");
      a.textContent = String(e.message || e);
    } finally {
      $("ask-btn").disabled = asking = false;
    }
  }
  // The agent may have queued an approval, written a file or logged a call.
  function refreshAfterRun() { loadApprovals(); loadMade(); loadActivity(); loadNotifications(); }

  $("ask-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const v = $("ask-input").value.trim();
    if (!v || asking) return;
    $("ask-input").value = "";
    ask(v).then(loadFeed);
  });
  document.querySelectorAll(".feature-action").forEach((button) => {
    button.addEventListener("click", () => {
      $("ask-input").value = button.dataset.prompt || "";
      $("ask-input").focus();
    });
  });
  $("ask-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); $("ask-form").requestSubmit(); }
  });
  $("summary-toggle").addEventListener("click", () => {
    const expanded = $("summary").classList.toggle("expanded");
    $("summary-toggle").textContent = expanded ? "Show less" : "Read full briefing";
    $("summary-toggle").setAttribute("aria-expanded", String(expanded));
  });
  if (matchMedia("(pointer: coarse)").matches) $("hint").textContent = "";
  else if (/Mac/.test(navigator.platform || navigator.userAgent)) $("hint").textContent = "⌘ Enter sends";

  // ---------- 🎙 voice: record, convert to 16 kHz WAV (Lemonade's Whisper reads WAV), transcribe on this machine ----------
  function encodeWav(samples, rate) {
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const v = new DataView(buf);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVE");
    str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    str(36, "data"); v.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([buf], { type: "audio/wav" });
  }
  async function toWav(blob) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    const decoded = await ctx.decodeAudioData(await blob.arrayBuffer());
    ctx.close();
    const rate = 16000;
    const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(decoded.duration * rate)), rate);
    const src = off.createBufferSource();
    src.buffer = decoded;
    src.connect(off.destination);
    src.start();
    return encodeWav((await off.startRendering()).getChannelData(0), rate);
  }

  let recording = null;
  async function dictate() {
    const btn = $("mic");
    const hint = $("hint");
    if (recording) { recording.stop(); return; }
    if (!navigator.mediaDevices || !window.MediaRecorder) {
      hint.textContent = "This browser can't record here. On a phone, open the kit with --lan (https).";
      return;
    }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (e) { hint.textContent = `Microphone blocked (${e.name}). Allow it in the browser.`; return; }
    const chunks = [];
    const rec = new MediaRecorder(stream);
    recording = rec;
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = async () => {
      recording = null;
      stream.getTracks().forEach((t) => t.stop());
      btn.textContent = "🎙";
      btn.classList.remove("on");
      const blob = new Blob(chunks, { type: rec.mimeType });
      if (blob.size < 1000) { hint.textContent = "Nothing was recorded. Check the microphone."; return; }
      hint.textContent = "Transcribing on this machine…";
      try {
        const form = new FormData();
        form.append("file", await toWav(blob), "question.wav");
        const r = await getJSON(`/api/apps/${APP}/transcribe`, { method: "POST", body: form });
        if (!r.text) { hint.textContent = "No speech recognised. Try again, closer to the microphone."; return; }
        const box = $("ask-input");
        box.value = [box.value.trim(), r.text.trim()].filter(Boolean).join(" ");
        hint.textContent = "Check the words, then press Ask.";
        box.focus();
      } catch (e) {
        hint.textContent = `Could not transcribe: ${e.message || e}`;
      }
    };
    rec.start();
    btn.textContent = "■";
    btn.classList.add("on");
    hint.textContent = "● Listening · press ■ when done";
  }
  $("mic").addEventListener("click", dictate);

  // ---------- demo reel ----------
  let reelRunning = false;
  async function demoReel() {
    if (reelRunning) { reelRunning = false; return; }
    let prompts = window.HOMEBASE_DEMO;
    if (!prompts) { try { prompts = (await getJSON("/api/homebase/demo")).prompts || []; } catch { prompts = []; } }
    if (!prompts.length) { $("hint").textContent = "No demo prompts found (apps/homebase/demo.yaml)."; return; }
    reelRunning = true;
    $("reel-btn").textContent = "■ Stop reel";
    for (let i = 0; i < prompts.length && reelRunning; i++) {
      $("hint").textContent = `Demo ${i + 1} of ${prompts.length}`;
      await ask(prompts[i]);
    }
    reelRunning = false;
    $("reel-btn").textContent = "▶ Demo reel";
    $("hint").textContent = "Reel done.";
    loadFeed();
  }
  $("reel-btn").addEventListener("click", demoReel);

  // ---------- notifications: bell count, list, desktop notifications when allowed ----------
  let notes = [];
  const notified = new Set((store("hb-notified") || "").split(",").filter(Boolean));
  const canNotify = () => "Notification" in window;

  function renderNotes() {
    const open = notes.filter((n) => !n.acked);
    $("bell-count").textContent = open.length;
    $("bell").classList.toggle("has", open.length > 0);
    $("bell").title = open.length ? `${open.length} notification${open.length === 1 ? "" : "s"}` : "Notifications";
    document.title = `${open.length ? `(${open.length}) ` : ""}Inbox · Hand Picked`;
    $("notes").replaceChildren(...(notes.length ? notes.map((n) => {
      const li = node("li", { class: n.acked ? "acked" : null },
        node("span", { class: "t" }, n.title || sentence(n.kind) || "Notification"),
        n.body ? node("p", {}, n.body) : null,
        node("p", { class: "meta" }, [when(n.created || n.when), n.source].filter(Boolean).join(" · ")),
        n.acked ? null : node("button", { type: "button", class: "ghost", onclick: () => ack(n) }, "Done"));
      return li;
    }) : [node("li", {}, empty("No notifications."))]));
    const p = canNotify() ? Notification.permission : "unsupported";
    $("notify-allow").hidden = p !== "default";
    $("notify-state").textContent = p === "granted" ? "Desktop notifications are on."
      : p === "denied" ? "Desktop notifications are blocked in this browser's site settings." : "";
  }

  async function ack(n) {
    n.acked = true; // optimistic
    renderNotes();
    try { await post(`/api/homebase/notifications/${encodeURIComponent(n.id)}/ack`); }
    catch { n.acked = false; renderNotes(); }
  }

  function desktopNotify(fresh) {
    if (!canNotify() || Notification.permission !== "granted") return;
    for (const n of fresh.slice(0, 3)) {
      try {
        const d = new Notification(n.title || "Hand Picked", { body: n.body || "", tag: `hb-${n.id}`, icon: "icons/icon-192.png" });
        d.onclick = () => { window.focus(); $("notes-dialog").showModal(); };
      } catch { /* some browsers only allow notifications from a service worker */ }
    }
  }

  async function loadNotifications() {
    try {
      const list = listOf(await getJSON("/api/homebase/notifications"), "notifications", "items");
      notes = list.slice().sort((a, b) => (toDate(b.created)?.getTime() || 0) - (toDate(a.created)?.getTime() || 0));
      const fresh = notes.filter((n) => !n.acked && n.id != null && !notified.has(String(n.id)));
      fresh.forEach((n) => notified.add(String(n.id)));
      if (fresh.length) store("hb-notified", [...notified].slice(-300).join(","));
      desktopNotify(fresh);
      $("bell").hidden = false;
    } catch (e) {
      notes = [];
      if (missing(e)) $("bell").hidden = true; // no notifications on this server: no bell
    }
    renderNotes();
  }

  $("bell").addEventListener("click", () => { renderNotes(); $("notes-dialog").showModal(); });
  $("notes-close").addEventListener("click", () => $("notes-dialog").close());
  $("notes-dialog").addEventListener("click", (e) => { if (e.target === $("notes-dialog")) $("notes-dialog").close(); });
  $("notify-allow").addEventListener("click", async () => {
    try { await Notification.requestPermission(); } catch { /* old Safari: callback form only */ }
    renderNotes();
  });

  // ---------- Check now ----------
  async function checkNow() {
    const btn = $("check-btn");
    btn.disabled = true;
    btn.textContent = "↻ Checking…";
    try {
      const r = await post("/api/homebase/check");
      const found = Array.isArray(r && r.notifications) ? r.notifications.length : r && (r.new ?? r.created ?? r.count);
      $("check-status").textContent = `Checked at ${hhmm(new Date())}${Number.isFinite(found) ? ` · ${found} new` : ""}`;
    } catch (e) {
      $("check-status").textContent = missing(e) ? "Check now is not on this server yet." : `Check failed: ${e.message || e}`;
    }
    btn.disabled = false;
    btn.textContent = "↻ Check now";
    loadAll();
  }
  $("check-btn").addEventListener("click", checkNow);

  // ---------- Add to inbox: file picker, phone camera, or drop files on the page ----------
  async function upload(files) {
    files = [...(files || [])];
    if (!files.length) return;
    const line = $("upload-status");
    line.textContent = `Adding ${files.length} file${files.length === 1 ? "" : "s"}…`;
    const form = new FormData();
    for (const f of files) form.append("files", f, f.name || "photo.jpg");
    try {
      const r = await getJSON("/api/homebase/inbox", { method: "POST", body: form });
      const n = listOf(r, "added", "files", "items").length || files.length;
      line.textContent = `Added ${n} file${n === 1 ? "" : "s"} to the inbox. Press Check now or ask “Process my inbox.”`;
      loadFeed();
      loadNotifications();
    } catch (e) {
      line.textContent = missing(e) ? "Adding to the inbox is not on this server yet." : `Could not add: ${e.message || e}`;
    }
  }
  $("add-btn").addEventListener("click", () => $("add-file").click());
  $("camera-btn").addEventListener("click", () => $("add-camera").click());
  $("add-file").addEventListener("change", (e) => { upload(e.target.files); e.target.value = ""; });
  $("add-camera").addEventListener("change", (e) => { upload(e.target.files); e.target.value = ""; });
  if (matchMedia("(pointer: coarse)").matches) $("camera-btn").hidden = false;

  let hint = null;
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  document.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    depth++;
    if (!hint) document.body.append(hint = node("div", { class: "drop-hint" }, "Drop to add to the inbox"));
  });
  document.addEventListener("dragleave", () => { if (--depth <= 0 && hint) { hint.remove(); hint = null; depth = 0; } });
  document.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  document.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    if (hint) { hint.remove(); hint = null; }
    upload(e.dataTransfer.files);
  });

  // ---------- tabs ----------
  const TABS = ["waiting", "made", "activity", "tools"];
  function showTab(name, focus) {
    if (!TABS.includes(name)) name = "waiting";
    for (const t of TABS) {
      const on = t === name;
      $(`tab-${t}`).setAttribute("aria-selected", String(on));
      $(`tab-${t}`).tabIndex = on ? 0 : -1;
      $(`panel-${t}`).hidden = !on;
    }
    if (focus) $(`tab-${name}`).focus();
    store("hb-tab", name);
  }
  for (const t of TABS) $(`tab-${t}`).addEventListener("click", () => showTab(t));
  document.querySelector(".tabs").addEventListener("keydown", (e) => {
    const i = TABS.findIndex((t) => $(`tab-${t}`).getAttribute("aria-selected") === "true");
    if (e.key === "ArrowRight") showTab(TABS[(i + 1) % TABS.length], true);
    else if (e.key === "ArrowLeft") showTab(TABS[(i + TABS.length - 1) % TABS.length], true);
  });
  showTab(store("hb-tab") || "waiting");

  // ---------- health line ----------
  async function loadHealth() {
    try {
      const o = (await getJSON("/api/health")).offline;
      $("offline-line").textContent = !o ? "offline guard: unknown" : o.on
        ? `offline guard on${o.blocked ? ` · ${o.blocked} blocked` : ""}` : "offline guard off";
    } catch {
      $("offline-line").textContent = "offline guard: unknown";
    }
  }

  // ---------- ⌘K commands ----------
  window.kitPalette?.provide(() => [
    { title: "Check now", hint: "look at the inbox, calendar and deadlines", group: "Hand Picked", run: checkNow },
    { title: "Add to inbox", hint: "files or a photo", group: "Hand Picked", run: () => $("add-file").click() },
    { title: "Notifications", hint: "what Hand Picked told you", group: "Hand Picked", run: () => $("bell").click() },
    ...TABS.map((t) => ({ title: `Show ${$(`tab-${t}`).firstChild.textContent}`, hint: "tab", group: "Hand Picked", run: () => showTab(t, true) })),
  ]);

  function loadAll() { loadBriefing(); loadApprovals(); loadFeed(); loadMade(); loadActivity(); loadNotifications(); }
  updateCounter();
  loadHealth();
  loadTools();
  loadAll();
  setInterval(() => { if (!document.hidden) { loadNotifications(); loadApprovals(); } }, POLL_MS);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { loadNotifications(); loadApprovals(); } });
})();
