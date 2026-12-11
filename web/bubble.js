// Kit desktop bubble (web/bubble.html): an orb that opens a chat panel; type, or click 🎙 / hold the orb to talk.
// Talks to the kit like every page: POST /api/apps/<app>/run {input, session}, /transcribe (WAV), /speak {text} (WAV).
// ?app=<name> picks the app (default homebase). ?demo=1, or no kit behind the page, gives canned answers badged DEMO.
// ?shell=1: shown by desktop/bubble.py (a transparent always-on-top GTK window on Ubuntu). The page then has no
// backdrop, and the window is sized by the shell: the page asks through window.webkit.messageHandlers.kit
// ({type: "open" | "closed" | "drag-start" | "drag" | "drag-end"}) and the shell calls window.kitBubble back.
"use strict";

(() => {
  const $ = (s) => document.querySelector(s);
  const params = new URLSearchParams(location.search);
  const APP = params.get("app") || "homebase";
  const SESSION = "bubble-" + new Date().toISOString().slice(0, 10);
  const bridge = params.get("shell") === "1" ? window.webkit?.messageHandlers?.kit : null;
  const post = (msg) => bridge?.postMessage(JSON.stringify(msg));
  if (bridge || params.get("bare") === "1") document.body.classList.add("bare");

  // The theme picked on the other pages (common.js keeps it in localStorage "lk-theme").
  try {
    const t = localStorage.getItem("lk-theme");
    if (t && t !== "default") document.documentElement.dataset.theme = t;
  } catch { /* private mode */ }

  const kit = $("#kit"), thread = $("#thread"), input = $("#input"), sendBtn = $("#send");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // want: the chat should be open; asked: the shell was asked for room and hasn't answered yet.
  const state = { live: false, mode: "idle", level: 0, outLevel: 0, busy: false, want: false, asked: false };
  const READY = "Ready · runs on this laptop";
  function setMode(m) { state.mode = m; kit.dataset.mode = m; }
  function status(t) { $("#status").textContent = t; }

  // ---------- the orb: one canvas blob whose shape and colour follow the mode ----------
  const tok = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const rgb = (c) => {
    const m = c.match(/^#([0-9a-f]{6})/i);
    return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) : [255, 212, 59];
  };
  let PAL;
  function palette() {
    const calm = [rgb(tok("--brand")), rgb(tok("--brand-solid"))], live = [rgb(tok("--accent-hi")), rgb(tok("--accent"))];
    PAL = { idle: calm, thinking: calm, listening: live, transcribing: live, speaking: [rgb(tok("--accent-fg")), rgb(tok("--accent-hi"))] };
  }
  palette();
  let col = PAL.idle.map((c) => c.slice());

  function drawOrb(cv, t, small) {
    const ctx = cv.getContext("2d"), S = cv.width, c = S / 2;
    ctx.clearRect(0, 0, S, S);
    const m = state.mode, lv = m === "speaking" ? state.outLevel : state.level;
    const busy = m === "thinking" || m === "transcribing";
    const r0 = S * (small ? 0.4 : 0.3);
    let amp = 0.035 + 0.012 * Math.sin(t * 1.4);
    if (m === "listening") amp = 0.04 + lv * 0.34;
    if (m === "speaking") amp = 0.035 + lv * 0.24;
    if (busy) amp = 0.06;
    const spin = busy ? 2.6 : 1;
    ctx.beginPath();
    for (let i = 0; i <= 72; i++) {
      const a = (i / 72) * Math.PI * 2;
      const w = Math.sin(3 * a + t * 1.3 * spin) * 0.5 + Math.sin(5 * a - t * 1.7 * spin) * 0.3 + Math.sin(2 * a + t * 0.8) * 0.2;
      const r = r0 * (1 + amp * w);
      i ? ctx.lineTo(c + Math.cos(a) * r, c + Math.sin(a) * r) : ctx.moveTo(c + Math.cos(a) * r, c + Math.sin(a) * r);
    }
    const [a, b] = col.map((v) => `rgb(${v.map(Math.round).join(",")})`);
    const g = ctx.createRadialGradient(c - r0 * 0.35, c - r0 * 0.4, r0 * 0.1, c, c, r0 * 1.15);
    g.addColorStop(0, "#fff8db"); g.addColorStop(0.35, a); g.addColorStop(1, b);
    ctx.fillStyle = g;
    if (!small) { ctx.shadowColor = a; ctx.shadowBlur = S * (0.12 + lv * 0.18); }
    ctx.fill();
    ctx.shadowBlur = 0;
    if (!small && busy) {   // a ring runs round the orb while the model works
      ctx.strokeStyle = a; ctx.lineWidth = S * 0.025; ctx.lineCap = "round"; ctx.globalAlpha = 0.85;
      ctx.beginPath(); ctx.arc(c, c, r0 * 1.38, t * 3.2, t * 3.2 + 1.7); ctx.stroke(); ctx.globalAlpha = 1;
    }
  }
  function frame(ms) {
    const t = reduced ? 0 : ms / 1000, target = PAL[state.mode] || PAL.idle;
    col = col.map((c, i) => c.map((v, j) => v + (target[i][j] - v) * 0.08));
    if (state.mode === "listening") readMic();
    if (state.mode === "speaking") readOut();
    else state.outLevel *= 0.9;
    drawOrb($("#orbCanvas"), t, false);
    drawOrb($("#mini"), t, true);
    if (state.mode === "listening" || state.mode === "transcribing") drawWave();
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  // ---------- open and close ----------
  // In a browser the panel just appears. In the shell the window grows first: "open" asks for it, and the shell
  // answers with kitBubble.shown({flipX, flipY}) once the window is big enough (flipped when the orb sits near a
  // screen edge). Closing runs the other way: the panel fades out, then "closed" lets the shell shrink the window.
  function open(v) {
    state.want = v;
    if (bridge && v) {
      if (kit.dataset.open !== "true" && !state.asked) { state.asked = true; post({ type: "open" }); }
      return;
    }
    show(v);
    if (bridge && !v) setTimeout(() => { if (!state.want) post({ type: "closed" }); }, 280);
  }
  function show(v) {
    kit.dataset.open = String(v);
    $("#orb").setAttribute("aria-expanded", String(v));
    $("#orb").setAttribute("aria-label", v ? "Hide Kit" : "Open Kit");
    if (v && state.mode !== "listening") setTimeout(() => input.focus(), 120);
  }
  window.kitBubble = {
    toggle: () => open(!state.want),
    talk: () => { open(true); state.mode === "listening" ? stopListening(true) : startListening(); },
    shown: ({ flipX = false, flipY = false } = {}) => {
      state.asked = false;
      if (!state.want) { post({ type: "closed" }); return; }
      kit.classList.toggle("flip-x", flipX);
      kit.classList.toggle("flip-y", flipY);
      requestAnimationFrame(() => show(true));
    },
  };
  $("#close").onclick = () => open(false);
  $("#newchat").onclick = () => { if (!state.busy) showEmpty(); };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { if (state.mode === "listening") stopListening(false); else open(false); }
    if (e.key === " " && e.ctrlKey) { e.preventDefault(); window.kitBubble.talk(); }
  });

  // Orb: click = open/close, hold 350 ms = talk until released, drag = move it. In a browser the orb moves on the
  // page and the panel opens on the roomier side; in the shell the whole window moves (screen deltas to the shell).
  (() => {
    const orb = $("#orb");
    let down = null, holdTimer = 0, held = false;
    orb.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      try { orb.setPointerCapture(e.pointerId); } catch { /* not an active pointer: dragging still works over the orb */ }
      const r = kit.getBoundingClientRect();
      down = { x: e.screenX, y: e.screenY, cx: e.clientX, cy: e.clientY, kx: r.left, ky: r.top, drag: false };
      held = false;
      holdTimer = setTimeout(() => { held = true; open(true); startListening(); }, 350);
    });
    orb.addEventListener("pointermove", (e) => {
      if (!down || held) return;
      const dx = e.screenX - down.x, dy = e.screenY - down.y;
      if (!down.drag && Math.hypot(dx, dy) > 5) {
        down.drag = true; clearTimeout(holdTimer);
        if (bridge) post({ type: "drag-start" });
      }
      if (!down.drag) return;
      if (bridge) { post({ type: "drag", dx, dy }); return; }
      kit.classList.add("moved");
      const x = Math.min(innerWidth - 24, Math.max(96, down.kx + e.clientX - down.cx));
      const y = Math.min(innerHeight - 24, Math.max(96, down.ky + e.clientY - down.cy));
      kit.style.setProperty("--x", x + "px"); kit.style.setProperty("--y", y + "px");
      kit.classList.toggle("flip-x", x - 72 < 400 && x < innerWidth / 2);
      kit.classList.toggle("flip-y", y < innerHeight / 2);
    });
    const up = () => {
      if (!down) return;
      clearTimeout(holdTimer);
      if (held) { if (state.mode === "listening") stopListening(true); }
      else if (down.drag) { if (bridge) post({ type: "drag-end" }); }
      else open(!state.want);
      down = null;
    };
    orb.addEventListener("pointerup", up);
    orb.addEventListener("pointercancel", up);
    orb.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(!state.want); }
    });
  })();

  // ---------- thread ----------
  const SUGGEST = [
    "What needs my attention today?",
    "Which bills are due this week?",
    "Draft a polite reply asking to move the meeting to Friday",
  ];
  function showEmpty() {
    const d = document.createElement("div");
    d.className = "empty";
    const h = document.createElement("h1"); h.textContent = "Hi, what can I do?";
    const p = document.createElement("p"); p.textContent = "Type, or hold the orb and talk. The models run on this laptop, Wi‑Fi optional.";
    const chips = document.createElement("div"); chips.className = "chips";
    for (const s of SUGGEST) {
      const b = document.createElement("button");
      b.className = "chip"; b.type = "button"; b.textContent = s;
      b.onclick = () => ask(s, "text");
      chips.append(b);
    }
    d.append(h, p, chips);
    thread.replaceChildren(d);
  }
  function bubble(cls, text) {
    thread.querySelector(".empty")?.remove();
    const d = document.createElement("div");
    d.className = "msg " + cls;
    if (text != null) d.textContent = text;
    thread.append(d);
    thread.scrollTop = thread.scrollHeight;
    return d;
  }
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // Just enough Markdown for a chat bubble: headings and **bold** become bold lines, list markers become bullets.
  const fmt = (s) => esc(s)
    .replace(/^#{1,6}\s+(.+?)\s*#*$/gm, "<b>$1</b>")
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/^\s*[-*] /gm, "• ");

  // /run is not streamed, so the page reveals the answer word by word.
  async function reveal(node, text) {
    node.classList.add("caret");
    const words = text.split(/(\s+)/);
    let out = "";
    for (let i = 0; i < words.length; i++) {
      out += words[i];
      if (i % 2 === 0) {
        node.innerHTML = fmt(out);
        thread.scrollTop = thread.scrollHeight;
        if (!reduced) await sleep(18);
      }
    }
    node.innerHTML = fmt(text);
    node.classList.remove("caret");
  }

  // ---------- ask ----------
  input.addEventListener("input", () => {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 120) + "px";
    sendBtn.disabled = !input.value.trim() || state.busy;
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); }
  });
  $("#composer").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = input.value.trim();
    if (!q || state.busy) return;
    input.value = "";
    input.dispatchEvent(new Event("input"));
    ask(q, "text");
  });

  async function ask(q, via) {
    if (state.busy) return;
    state.busy = true;
    sendBtn.disabled = true;
    const me = bubble("me", q);
    if (via === "voice") {
      const s = document.createElement("span"); s.className = "via"; s.textContent = "by voice"; me.append(s);
    }
    const ai = bubble("ai");
    ai.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
    setMode("thinking"); status("Thinking…");
    const t0 = performance.now();
    try {
      const r = state.live ? await liveRun(q) : await demoRun(q);
      const ms = Math.round(performance.now() - t0);
      const body = document.createElement("span");
      ai.replaceChildren(body);
      setMode("idle");
      const spoken = via === "voice" ? speak(r.text) : null;
      await reveal(body, r.text);
      addMeta(ai, r, ms);
      if (!spoken) status(READY);
      await spoken;
    } catch (err) {
      ai.remove();
      bubble("err", "Couldn't answer: " + err.message);
      setMode("idle"); status(READY);
    } finally {
      state.busy = false;
      sendBtn.disabled = !input.value.trim();
    }
  }
  function addMeta(node, r, ms) {
    const m = document.createElement("div");
    m.className = "meta";
    m.append(`${(ms / 1000).toFixed(1)} s${r.model ? " · " + r.model : ""}`);
    const b = document.createElement("button");
    b.type = "button"; b.title = "Read aloud";
    b.innerHTML = '<svg viewBox="0 0 24 24"><path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 6a9 9 0 0 1 0 12"/></svg>Listen';
    b.onclick = () => { if (state.mode === "idle") speak(r.text); };
    m.append(b);
    node.append(m);
  }

  async function api(path, opts) {
    const r = await fetch(path, opts);
    if (!r.ok) {
      let msg = `${r.status} ${r.statusText}`;
      try { const j = await r.json(); msg = j.detail || j.error || msg; } catch { /* not JSON */ }
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return r;
  }
  async function liveRun(q) {
    const r = await api(`/api/apps/${encodeURIComponent(APP)}/run`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ input: q, session: SESSION }),
    });
    const j = await r.json();
    return { text: (j.text || "").trim() || "(no answer)", model: j.model };
  }

  // ---------- demo answers: only without a kit behind the page, and badged DEMO ----------
  const DEMO = [
    [/attention|today/i, "Three things today:\n- **Electricity bill** €84.20 is due Friday. I drafted the payment QR, nothing is paid.\n- **Dentist** at 15:30, 25 min away. Leave by 15:00.\n- **Anna** asked twice about the Lisbon dates. A reply draft is ready for you to check."],
    [/bill|due|pay/i, "Two bills this week:\n- **Electricity** €84.20, due Friday.\n- **Phone** €19.99, due Sunday (direct debit, nothing to do).\nI can make the payment QR for the electricity bill."],
    [/reply|draft|meeting/i, "Draft:\n\nHi Jonas,\nWould Friday work instead? I'm free from 10:00 to 12:00 and after 14:00. Sorry for the shuffle.\n\nBest,\nSam\n\nIt's in Drafts. I won't send it until you say so."],
  ];
  const DEMO_SPOKEN = ["What needs my attention today?", "Which bills are due this week?"];
  let demoSaid = 0;
  async function demoRun(q) {
    await sleep(700 + Math.random() * 500);
    const hit = DEMO.find(([re]) => re.test(q));
    return { text: hit ? hit[1] : `Demo mode has no model. Open this page from the kit and "${q}" goes to Lemonade on this laptop.`, model: "demo" };
  }

  // ---------- voice in: mic → level for the orb → 16 kHz mono WAV → /transcribe ----------
  const mic = { stream: null, ctx: null, an: null, proc: null, chunks: [], t0: 0, lastVoice: 0, heard: false, fake: false, buf: null };
  const levels = [];
  $("#mic").onclick = () => startListening();
  $("#stop").onclick = () => stopListening(true);

  async function startListening() {
    if (state.busy || state.mode === "listening" || state.mode === "transcribing") return;
    open(true);
    setMode("listening"); status("Listening…");
    Object.assign(mic, { chunks: [], t0: performance.now(), heard: false, lastVoice: performance.now(), fake: false });
    levels.length = 0;
    try {
      mic.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
      if (state.mode !== "listening") { mic.stream.getTracks().forEach((t) => t.stop()); return; }   // stopped meanwhile
      mic.ctx = new AudioContext();
      const src = mic.ctx.createMediaStreamSource(mic.stream);
      mic.an = mic.ctx.createAnalyser();
      mic.an.fftSize = 1024;
      mic.buf = new Float32Array(mic.an.fftSize);
      src.connect(mic.an);
      mic.proc = mic.ctx.createScriptProcessor(4096, 1, 1);
      mic.proc.onaudioprocess = (e) => mic.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
      src.connect(mic.proc);
      mic.proc.connect(mic.ctx.destination);
    } catch (err) {
      if (state.live) {
        setMode("idle"); status(READY);
        bubble("err", "Microphone not available: " + err.message);
        return;
      }
      mic.fake = true;   // demo without a microphone: a simulated voice, so the animation can still be seen
      status("Listening… (simulated, no microphone)");
      setTimeout(() => state.mode === "listening" && stopListening(true), 2600);
    }
  }
  function readMic() {
    const now = performance.now();
    let lv = 0;
    if (mic.fake) {
      const t = now / 1000;
      lv = Math.max(0, 0.35 + 0.3 * Math.sin(t * 9) * Math.sin(t * 2.3) + (Math.random() - 0.5) * 0.2);
    } else if (mic.an) {
      mic.an.getFloatTimeDomainData(mic.buf);
      let s = 0;
      for (const v of mic.buf) s += v * v;
      lv = Math.min(1, Math.sqrt(s / mic.buf.length) * 7);
      if (lv > 0.12) { mic.heard = true; mic.lastVoice = now; }
      if (mic.heard && now - mic.lastVoice > 1300) stopListening(true);   // a pause after speech ends the question
      else if (!mic.heard && now - mic.t0 > 8000) stopListening(false);   // nothing said: give up quietly
    }
    state.level += (lv - state.level) * 0.35;
    levels.push(state.level);
    if (levels.length > 64) levels.shift();
    const s = Math.floor((now - mic.t0) / 1000);
    $("#listenLabel").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  function drawWave() {
    const cv = $("#wave"), dpr = devicePixelRatio || 1;
    const w = Math.round(cv.clientWidth * dpr), h = Math.round(cv.clientHeight * dpr);
    if (!w || !h) return;
    if (cv.width !== w) cv.width = w;
    if (cv.height !== h) cv.height = h;
    const ctx = cv.getContext("2d");
    ctx.clearRect(0, 0, w, h);
    const n = 40, gap = w / n, bw = Math.max(2, gap * 0.45);
    ctx.fillStyle = tok("--accent-fg");
    for (let i = 0; i < n; i++) {
      const v = state.mode === "transcribing"
        ? 0.12 + 0.1 * Math.sin(performance.now() / 160 + i * 0.5)
        : levels[levels.length - n + i] ?? 0;
      const bh = Math.max(bw, v * h * 0.95);
      ctx.globalAlpha = 0.35 + 0.65 * (i / n);
      ctx.beginPath();
      ctx.roundRect(i * gap + (gap - bw) / 2, (h - bh) / 2, bw, bh, bw / 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  async function stopListening(send) {
    if (state.mode !== "listening") return;
    const chunks = mic.chunks, rate = mic.ctx?.sampleRate, fake = mic.fake;
    mic.stream?.getTracks().forEach((t) => t.stop());
    mic.proc?.disconnect();
    mic.ctx?.close();
    Object.assign(mic, { stream: null, ctx: null, an: null, proc: null });
    state.level = 0;
    if (!send) { setMode("idle"); status(READY); return; }
    setMode("transcribing"); status("Transcribing…");
    $("#listenLabel").textContent = "Transcribing…";
    try {
      let text;
      if (state.live && !fake) {
        if (!chunks.length) throw new Error("no audio was recorded");
        const fd = new FormData();
        fd.append("file", wav(chunks, rate), "speech.wav");
        const r = await api(`/api/apps/${encodeURIComponent(APP)}/transcribe`, { method: "POST", body: fd });
        text = ((await r.json()).text || "").trim();
      } else {
        await sleep(600);
        text = DEMO_SPOKEN[demoSaid++ % DEMO_SPOKEN.length];
      }
      setMode("idle");
      if (!text) { status("Didn't catch that · try again"); return; }
      ask(text, "voice");
    } catch (err) {
      setMode("idle"); status(READY);
      bubble("err", "Couldn't transcribe: " + err.message);
    }
  }
  function wav(chunks, rate) {   // Float32 chunks at the device rate -> 16 kHz mono 16-bit PCM WAV (what Whisper wants)
    const len = chunks.reduce((n, c) => n + c.length, 0), all = new Float32Array(len);
    let o = 0;
    for (const c of chunks) { all.set(c, o); o += c.length; }
    const ratio = rate / 16000, n = Math.floor(len / ratio), pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const v = Math.max(-1, Math.min(1, all[Math.floor(i * ratio)]));
      pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    const buf = new ArrayBuffer(44 + pcm.byteLength), d = new DataView(buf);
    const str = (p, s) => [...s].forEach((ch, i) => d.setUint8(p + i, ch.charCodeAt(0)));
    str(0, "RIFF"); d.setUint32(4, 36 + pcm.byteLength, true); str(8, "WAVEfmt "); d.setUint32(16, 16, true);
    d.setUint16(20, 1, true); d.setUint16(22, 1, true); d.setUint32(24, 16000, true); d.setUint32(28, 32000, true);
    d.setUint16(32, 2, true); d.setUint16(34, 16, true); str(36, "data"); d.setUint32(40, pcm.byteLength, true);
    new Int16Array(buf, 44).set(pcm);
    return new Blob([buf], { type: "audio/wav" });
  }

  // ---------- voice out: /speak → WAV; its loudness drives the orb ----------
  const out = { an: null, ctx: null, buf: null };
  async function speak(text) {
    setMode("speaking"); status("Speaking…");
    try {
      if (!state.live) {   // demo: no voice; the orb pulses about as long as the answer would take to say
        const end = performance.now() + Math.min(9000, text.split(/\s+/).length * 230);
        while (performance.now() < end && state.mode === "speaking") {
          const t = performance.now() / 1000;
          state.outLevel = 0.25 + 0.25 * Math.abs(Math.sin(t * 7) * Math.sin(t * 2.1));
          await sleep(30);
        }
        return;
      }
      const r = await api(`/api/apps/${encodeURIComponent(APP)}/speak`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }),
      });
      const url = URL.createObjectURL(await r.blob());
      const el = new Audio(url);
      out.ctx ??= new AudioContext();
      const src = out.ctx.createMediaElementSource(el);
      out.an = out.ctx.createAnalyser();
      out.an.fftSize = 512;
      out.buf = new Float32Array(out.an.fftSize);
      src.connect(out.an);
      out.an.connect(out.ctx.destination);
      await el.play();
      await new Promise((res) => { el.onended = res; el.onerror = res; });
      URL.revokeObjectURL(url);
    } catch (err) {
      bubble("err", "Couldn't speak: " + err.message);
    } finally {
      out.an = null;
      if (state.mode === "speaking") { setMode("idle"); status(READY); }
    }
  }
  function readOut() {
    if (!out.an) return;
    out.an.getFloatTimeDomainData(out.buf);
    let s = 0;
    for (const v of out.buf) s += v * v;
    state.outLevel += (Math.min(1, Math.sqrt(s / out.buf.length) * 6) - state.outLevel) * 0.4;
  }

  // ---------- start: is there a kit behind this page? ----------
  (async () => {
    showEmpty();
    if (params.get("demo") !== "1" && location.protocol.startsWith("http")) {
      try {
        const ctl = new AbortController();
        setTimeout(() => ctl.abort(), 1500);
        const r = await fetch("/api/health", { signal: ctl.signal, cache: "no-store" });
        state.live = r.ok && (r.headers.get("content-type") || "").includes("json");
      } catch { state.live = false; }
    }
    const b = $("#badge");
    if (state.live) { b.textContent = "LOCAL"; b.title = `localhack-kit · app ${APP}`; }
    else { b.textContent = "DEMO"; b.classList.add("demo"); b.title = "Canned answers: open this page from the kit for real models"; }
    post({ type: "ready" });
  })();
})();
