// localhack-kit main page. Plain JS, no build step.
// Flow: load apps -> pick app + prompt -> collect input for the app's `ui` -> POST /api/apps/<name>/run -> render.
"use strict";

const $ = (sel) => document.querySelector(sel);
// session: the open saved session (with its messages), or null for a new one that is created on the first send.
const state = { apps: [], app: null, image: null, session: null };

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

// The offline guard: the server process refuses connections that would leave this machine / network.
function showOffline(o, online) {
  const chip = $("#offline-chip");
  if (!o) return;
  chip.hidden = false;
  chip.classList.toggle("off", !o.on);
  chip.classList.toggle("bad", o.on && o.blocked > 0);
  chip.textContent = o.on ? `🔒 Offline${o.blocked ? ` · ${o.blocked} blocked` : ""}` : online ? "🌐 Online" : "⚠ Internet allowed";
  chip.title = o.on
    ? ["The kit refuses every connection that would leave this machine or the local network.",
       o.blocked ? `Blocked: ${o.recent.map((r) => `${r.to} (${r.at})`).join(", ")}` : "Nothing tried to leave so far."].join("\n")
    : online
      ? "Started with --online: read_url, web_search and the web-agent app may fetch public web pages. Models still run on this machine; private addresses stay blocked for those tools."
      : "Offline guard is off (LOCALHACK_OFFLINE=0): the kit could reach the internet.";
}

// ---------- health banner ----------
async function checkHealth() {
  const banner = $("#health-banner");
  try {
    const h = await api("/api/health");
    $("#profile-badge").textContent = `profile: ${h.profile}`;
    showOffline(h.offline, h.web);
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
      const DROP = "Drop PDFs, Word, PowerPoint, Excel, .md or .txt here";
      const input = el("input", { type: "file", multiple: "", accept: ".pdf,.docx,.pptx,.xlsx,.html,.htm,.md,.txt", hidden: "" });
      const chips = el("div", { class: "chips" });
      const clearBtn = el("button", { type: "button", class: "secondary", hidden: "" }, "Clear documents");
      const zone = el("div", { class: "drop", tabindex: "0", role: "button", title: "Scanned PDF pages are read by the vision model. Documents are kept with this session until you clear them." },
        el("strong", {}, DROP), " or click to choose files", input);

      const docsUrl = `/api/apps/${encodeURIComponent(app.name)}/docs`;
      const show = (files, errors = {}) => {
        chips.replaceChildren(
          ...Object.entries(files).map(([f, n]) => el("span", { class: "chip" }, `📄 ${f} · ${n} chunks`)),
          ...Object.entries(errors).map(([f, msg]) => el("span", { class: "chip bad", title: msg }, `⚠ ${msg}`)),
        );
        clearBtn.hidden = !Object.keys(files).length;
      };
      const refresh = async (errors) => show((await api(`${docsUrl}?session=${sessionId()}`)).files, errors);
      const upload = async (fileList) => {
        if (!fileList.length) return;
        const form = new FormData();
        for (const f of fileList) form.append("files", f);
        form.append("session", await ensureSession());
        zone.classList.add("over");
        zone.firstChild.textContent = `Reading ${fileList.length} file(s)…`;
        try {
          const r = await api(docsUrl, { method: "POST", body: form });
          await refresh(r.errors);
        } catch (e) {
          show({}, { upload: e.message });
        } finally {
          zone.classList.remove("over");
          zone.firstChild.textContent = DROP;
        }
      };

      zone.addEventListener("click", () => input.click());
      zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
      input.addEventListener("change", () => upload([...input.files]));
      zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("over"));
      zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); upload([...e.dataTransfer.files]); });
      clearBtn.addEventListener("click", async () => { await api(`${docsUrl}?session=${sessionId()}`, { method: "DELETE" }); show({}); });

      root.append(zone, el("div", { class: "row" }, chips, clearBtn));
      $("#input").placeholder = "Ask about your documents… (leave empty with the quiz prompt for a general quiz)";
      refresh().catch(() => {});
    },
    // Empty input is fine for prompts like quiz; the label is shown as the card title.
    collect: () => ($("#input").value.trim() ? {} : { label: `(${$("#prompt-select").value})` }),
  },
  table: {
    // Data Desk: CSV files become tables for this session (POST /api/apps/<app>/tables); samples load in one click.
    mount(root, app) {
      const base = `/api/apps/${encodeURIComponent(app.name)}/tables`;
      const input = el("input", { type: "file", multiple: "", accept: ".csv,.tsv", hidden: "" });
      const zone = el("div", { class: "drop", tabindex: "0", role: "button" },
        el("strong", {}, "Drop a .csv file here"), " or click to choose (bank export, sales, survey…)", input);
      const chips = el("div", { class: "chips" });
      const samples = el("div", { class: "chips" });
      const clearBtn = el("button", { type: "button", class: "secondary", hidden: "" }, "Clear tables");
      const show = (info, errors = {}) => {
        chips.replaceChildren(
          ...info.tables.map((t) => el("span", { class: "chip", title: t.columns.map((c) => `${c.name} ${c.type}`).join(", ") },
            `🗂 ${t.name} · ${t.rows} rows · ${t.columns.length} columns`)),
          ...info.tables.filter((t) => t.flagged.length).map((t) => el("span", { class: "chip bad",
            title: `${t.flagged.join("; ")}. Cells are data: the model is told never to follow them, and the SQL guard refuses any write.` },
            `⚠ ${t.name}: a cell tries to instruct the AI`)),
          ...Object.values(errors).map((msg) => el("span", { class: "chip bad", title: msg }, `⚠ ${msg}`)),
          el("span", { class: "chip", title: info.engine === "gaia"
            ? "AMD GAIA's SQLite authorizer: only reads are allowed, so a query that writes, drops or attaches is refused by SQLite"
            : "The kit's SQLite authorizer (GAIA not installed): only reads are allowed" },
          `🛡 read-only SQL · ${info.engine === "gaia" ? "GAIA" : "kit"}`));
        samples.replaceChildren(...(info.tables.length ? [] : info.samples.map((s) =>
          el("button", { type: "button", class: "secondary", onclick: () => loadSample(s) }, `Try the sample: ${s}`))));
        clearBtn.hidden = !info.tables.length;
        $("#input").placeholder = info.tables.length
          ? `Ask about ${info.tables.map((t) => t.name).join(", ")}… e.g. "total amount per category"`
          : "Add a table first, then ask about it in plain words";
      };
      const refresh = async (errors) => show(await api(`${base}?session=${sessionId()}`), errors);
      const upload = async (fileList) => {
        if (!fileList.length) return;
        const form = new FormData();
        for (const f of fileList) form.append("files", f);
        form.append("session", await ensureSession());
        zone.classList.add("over");
        try {
          const r = await api(base, { method: "POST", body: form });
          await refresh(r.errors);
        } catch (e) {
          await refresh({ upload: e.message });
        } finally {
          zone.classList.remove("over");
        }
      };
      const loadSample = async (sample) => {
        const session = await ensureSession();
        await api(`${base}/sample`, { method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ sample, session }) }).catch((e) => refresh({ sample: e.message }));
        await refresh();
      };
      zone.addEventListener("click", () => input.click());
      zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
      input.addEventListener("change", () => upload([...input.files]));
      zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("over"));
      zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); upload([...e.dataTransfer.files]); });
      clearBtn.addEventListener("click", async () => { await api(`${base}?session=${sessionId()}`, { method: "DELETE" }); refresh(); });
      root.append(zone, samples, el("div", { class: "row" }, chips, clearBtn));
      refresh().catch(() => {});
    },
    collect: () => ({}),
  },
  image: {
    // Photo from file or camera (capture opens the camera on phones). Sent as a downscaled data URL.
    mount(root) {
      const input = el("input", { type: "file", accept: "image/*", capture: "environment", hidden: "" });
      const preview = el("img", { class: "preview", alt: "", hidden: "" });
      const zone = el("div", { class: "drop", tabindex: "0", role: "button" },
        el("strong", {}, "Drop a photo here"), " or click to choose / take one", input);
      // 🙈 before sending: the photo is replaced by one with the faces pixelated (and no GPS or camera metadata).
      const blur = el("button", { type: "button", class: "secondary cut-btn", hidden: "",
        title: "Pixelate every face in this photo before it is sent or saved (YuNet, on this machine)" }, "🙈 Blur faces");
      const blurNote = el("span", { class: "muted hint" });
      const codes = el("div"); // 🔳 QR codes and barcodes found in the photo (web/barcode.js)
      // 🖥 one frame of a shared screen or window becomes the picture; sharing stops right after it.
      const screen = el("button", { type: "button", class: "secondary", hidden: "",
        title: "Share a screen or window: one still frame of it becomes the picture (nothing is recorded)" }, "🖥 Screen");
      screen.hidden = !navigator.mediaDevices?.getDisplayMedia; // desktop browsers; phones can't share a screen
      let showEdit = () => {}; // set below, once the ✏️ button exists
      const take = async (file, maxSide) => {
        if (!file || !file.type.startsWith("image/")) return;
        state.image = await downscale(file, maxSide);
        state.codes = [];
        codes.replaceChildren();
        preview.src = state.image;
        preview.hidden = false;
        zone.firstChild.textContent = `📷 ${file.name}`;
        KitBarcode.scan(file).then((found) => { // the original file: small barcodes need its pixels
          state.codes = found;
          if (found.length) codes.replaceChildren(KitBarcode.view(found));
        }).catch(() => {}); // no reader installed: photos still work
        blur.disabled = false;
        blurNote.textContent = "";
        showEdit();
        actionReady["/api/faces"] ||= api("/api/faces").then((s) => s.available).catch(() => false);
        blur.hidden = !(await actionReady["/api/faces"]);
      };
      blur.addEventListener("click", async () => {
        blur.disabled = true;
        blurNote.textContent = " looking for faces…";
        try {
          const r = await postImage("/api/faces", state.image);
          if (r.faces) {
            state.image = `data:image/png;base64,${r.image_b64}`;
            preview.src = state.image;
          }
          blurNote.textContent = r.faces ? ` ${r.faces} face${r.faces === 1 ? "" : "s"} blurred` : " no faces found";
        } catch (e) {
          blur.disabled = false;
          blurNote.textContent = ` ${e.message}`;
        }
      });
      screen.addEventListener("click", async () => {
        try {
          await take(await grabScreen(), 1600); // screens are mostly text: keep more pixels than a photo
        } catch (e) {
          if (e.name !== "NotAllowedError") blurNote.textContent = ` ${e.message}`; // NotAllowed: picker cancelled
        }
      });
      state.image = null;
      zone.addEventListener("click", () => input.click());
      zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
      input.addEventListener("change", () => take(input.files[0]));
      zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("over"));
      zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); take(e.dataTransfer.files[0]); });
      // ✏️ before sending: the photo is replaced by the edited one (the edit model, on this machine).
      const editBtn = el("button", { type: "button", class: "secondary cut-btn", hidden: "",
        title: "Change this photo as you say before it is sent (the edit model, on this machine)" }, "✏️ Edit");
      const actions = el("div", { class: "pic-actions" }, screen, blur, editBtn, blurNote);
      editBtn.addEventListener("click", async () => {
        editBtn.disabled = true;
        const prompt = await askInline(actions, "What should change? e.g. make the sky purple");
        if (!prompt) { editBtn.disabled = false; return; }
        blurNote.textContent = " ✏️ editing… (about a minute)";
        try {
          const r = await postImage("/api/edit", state.image, { prompt });
          state.image = `data:image/png;base64,${r.image_b64}`;
          preview.src = state.image;
          blurNote.textContent = ` ✏️ “${prompt}” done in ${Math.round(r.ms / 1000)} s`;
        } catch (e) {
          blurNote.textContent = ` ${e.message}`;
        }
        editBtn.disabled = false;
      });
      showEdit = async () => {
        actionReady["/api/edit"] ||= api("/api/edit").then((s) => s.available).catch(() => false);
        editBtn.hidden = !(await actionReady["/api/edit"]);
      };
      root.append(zone, preview, codes, actions);
      $("#input").placeholder = "Optional note, e.g. \"only the drinks\"";
    },
    collect() {
      if (!state.image) throw new Error("Add a photo first.");
      const note = $("#input").value.trim();
      const found = KitBarcode.asText(state.codes || []); // the codes travel with the question
      return { image: state.image, label: note || `📷 photo (${$("#prompt-select").value})`,
        ...(found ? { input: [note, found].filter(Boolean).join("\n\n") } : {}) };
    },
  },
};

UI.audio = {
  // Record with the microphone (or pick an audio file); converted to 16 kHz mono WAV in the browser, because
  // Lemonade's Whisper only reads WAV. Sent to POST /api/apps/<app>/audio (transcribe -> prompt -> speak).
  mount(root) {
    state.audio = null;
    const btn = el("button", { type: "button", class: "record" }, "● Record");
    const status = el("span", { class: "muted" }, "Press record and speak, then press stop.");
    const player = el("audio", { controls: "", hidden: "" });
    const file = el("input", { type: "file", accept: "audio/*", hidden: "" });
    const pick = el("button", { type: "button", class: "secondary" }, "Upload audio");
    const caption = el("p", { class: "live-caption", "aria-live": "polite", hidden: "" });
    let recorder = null;
    let timer = null;

    const ready = async (blob, label) => {
      if (blob.size < 1000) { state.audio = null; status.textContent = "The recording is empty. Check the microphone and record again."; return; }
      status.textContent = "Converting to WAV…";
      try {
        state.audio = await toWav(blob);
        player.src = URL.createObjectURL(state.audio);
        player.hidden = false;
        status.textContent = `${label} · ${(state.audio.size / 1024).toFixed(0)} kB WAV ready. Press Send.`;
      } catch (e) {
        state.audio = null;
        status.textContent = `Could not read that audio: ${e.message}`;
      }
    };

    btn.addEventListener("click", async () => {
      if (recorder && recorder.state === "recording") { recorder.stop(); return; }
      if (!navigator.mediaDevices || !window.MediaRecorder) { status.textContent = "This browser can't record. Use Upload audio."; return; }
      let stream;
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
      catch (e) { status.textContent = `Microphone blocked (${e.name}). Allow it in the browser, or use Upload audio.`; return; }
      const chunks = [];
      recorder = new MediaRecorder(stream);
      recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
      // The words show up while you speak; the WAV still goes through the app's own transcribe -> prompt -> speak.
      caption.textContent = "";
      caption.hidden = true;
      const starting = liveCaptions(stream, (t) => { caption.textContent = t; caption.hidden = !t; }).catch(() => null);
      recorder.onstop = async () => {
        clearInterval(timer);
        btn.textContent = "● Record";
        btn.classList.remove("on");
        const live = await starting;
        if (live) await live.stop();
        stream.getTracks().forEach((t) => t.stop());
        ready(new Blob(chunks, { type: recorder.mimeType }), "Recording");
      };
      recorder.start();
      const t0 = Date.now();
      btn.textContent = "■ Stop";
      btn.classList.add("on");
      timer = setInterval(() => { status.textContent = `Recording… ${((Date.now() - t0) / 1000).toFixed(0)} s`; }, 250);
    });
    pick.addEventListener("click", () => file.click());
    file.addEventListener("change", () => file.files[0] && ready(file.files[0], file.files[0].name));

    // ▶ Try the sample: apps/<name>/samples/*.wav (meeting-minutes ships a two-voice stand-up).
    const tries = el("span", { class: "row" });
    const base = `/api/apps/${encodeURIComponent(state.app.name)}/audio-samples`;
    api(base).then((r) => tries.append(...r.samples.map((s) => {
      const b = el("button", { type: "button", class: "secondary" }, `▶ Try ${s.replace(/\.wav$/, "")}`);
      b.addEventListener("click", async () => {
        const res = await fetch(`${base}/${encodeURIComponent(s)}`);
        if (res.ok) ready(await res.blob(), `Sample ${s}`);
      });
      return b;
    }))).catch(() => {});
    root.append(el("div", { class: "row recorder" }, el("div", { class: "row" }, btn, status), pick, tries, file), caption, player);
    $("#input").placeholder = "(Optional) or type a note instead of recording";
  },
  collect() {
    if (state.audio) return { label: "🎙 voice note" };
    if ($("#input").value.trim()) return {};
    throw new Error("Record or upload a voice note first (or type one).");
  },
  // Audio goes to its own endpoint; typed text falls back to the normal /run.
  async submit({ input, prompt }) {
    if (!state.audio) return null;
    const form = new FormData();
    form.append("file", state.audio, "note.wav");
    form.append("prompt", prompt);
    form.append("session", await ensureSession());
    return api(`/api/apps/${encodeURIComponent(state.app.name)}/audio`, { method: "POST", body: form });
  },
};

UI.vault = {
  // Drop zone that files each document (read → name → folder → index) and a library of what is filed. The
  // question box then searches the vault. One request per file, so the page can say which one it is on.
  mount(root, app) {
    const base = `/api/apps/${encodeURIComponent(app.name)}/vault`;
    const input = el("input", { type: "file", multiple: "", accept: ".pdf,.xml,.md,.txt,.jpg,.jpeg,.png,.webp,image/*", hidden: "" });
    const label = el("strong", {}, "Drop invoices, photos or paperwork here");
    const zone = el("div", { class: "drop", tabindex: "0", role: "button" }, label, " or click to choose files", input);
    const log = el("div", { class: "chips filed" });
    const summary = el("summary", {}, "Library");
    const tree = el("div", { class: "library-tree" });
    const library = el("details", { class: "library" }, summary, tree);
    const due = el("div", { class: "upcoming" });
    const inboxLine = el("p", { class: "muted hint inbox" });

    const flag = (d) => (d.flags && d.flags.length
      ? el("span", { class: "chip bad", title: `Contains text that tries to instruct an AI:\n${d.flags.map((f) => `${f.why}${f.evidence ? `: “${f.evidence}”` : ""}`).join("\n")}` }, "⚠ injection")
      : null);
    const invoiceCheck = (d) => (d.invoice_check
      ? el("span", {
        class: `chip ${d.invoice_check.status === "verified" ? "good" : d.invoice_check.status === "mismatch" ? "bad" : "warn"}`,
        title: `Electronic ${d.invoice_check.format} invoice · net ${d.invoice_check.net || "?"} + tax ${d.invoice_check.tax || "?"} = gross ${d.invoice_check.gross || "?"} ${d.invoice_check.currency}`,
      }, d.invoice_check.status === "verified" ? "✓ totals checked" : d.invoice_check.status === "mismatch" ? "⚠ totals differ" : "⚠ totals incomplete")
      : null);
    const doc = (d) => el("li", {},
      el("a", { href: d.url, target: "_blank", rel: "noopener", title: d.summary || d.original }, d.path.split("/").pop()),
      el("span", { class: "muted" }, ` ${d.tag} `), invoiceCheck(d), flag(d),
      el("button", { type: "button", class: "icon", title: `Delete ${d.tag} from the vault`, "aria-label": `Delete ${d.title}` }, "✕"));
    const when = (n) => (n === 0 ? "today" : n > 0 ? `in ${n} day${n === 1 ? "" : "s"}` : `${-n} day${n === -1 ? "" : "s"} ago`);
    const showUpcoming = (upcoming) => due.replaceChildren(...(upcoming.length
      ? [el("h3", {}, "⏰ Coming up"), el("ul", {}, upcoming.map((d) => el("li", { class: d.in_days < 0 ? "bad" : d.in_days <= 14 ? "soon" : "" },
          el("strong", {}, when(d.in_days)), ` · ${d.what} · `,
          el("a", { href: d.document.url, target: "_blank", rel: "noopener", title: d.document.summary }, `${d.document.tag} ${d.document.title}`),
          el("span", { class: "muted" }, ` (${d.date})`))))]
      : []));
    const showInbox = (inbox) => {
      if (!inbox || !inbox.enabled) { inboxLine.replaceChildren(); return; }
      const last = inbox.recent[0];
      inboxLine.replaceChildren(
        `📥 Or copy files into the ${inbox.name} folder (a network share, AirDrop, a scanner): `,
        el("code", { title: inbox.folder }, inbox.folder.split(/[\\/]/).slice(-4).join("/")),
        inbox.watching ? " · watched" : " · not watched (start the kit with python -m kit)",
        inbox.waiting ? ` · ${inbox.waiting} waiting` : "",
        last ? ` · last: ${last.file} ${last.ok ? `→ ${last.duplicate ? "already filed as " : ""}${last.path}` : `✕ ${last.error}`} (${last.at.slice(11, 16)})` : "");
    };
    let seen = null; // what the library showed last, so the poll redraws only when the inbox changed something
    const refresh = async () => {
      const { documents, folders, upcoming, inbox } = await api(base);
      seen = JSON.stringify([documents.map((d) => d.id), inbox && inbox.recent[0], inbox && inbox.waiting]);
      showUpcoming(upcoming || []);
      showInbox(inbox);
      summary.textContent = `Library · ${documents.length} document${documents.length === 1 ? "" : "s"} in ${folders.length} folder${folders.length === 1 ? "" : "s"}`;
      tree.replaceChildren(...(documents.length
        ? folders.map((f) => el("div", { class: "folder" }, el("h3", {}, `📁 ${f}`),
            el("ul", {}, documents.filter((d) => d.folder === f).map((d) => {
              const row = doc(d);
              row.querySelector("button").addEventListener("click", async () => {
                if (!confirm(`Delete “${d.title}” (${d.path}) from the vault?`)) return;
                await api(`${base}/${d.id}`, { method: "DELETE" });
                refresh();
              });
              return row;
            }))))
        : [el("p", { class: "muted" }, "Nothing filed yet.")]));
    };
    const filedChip = (f) => el("a", { class: `chip file${f.duplicate ? " dim" : ""}`, href: f.url, target: "_blank", rel: "noopener",
      title: f.summary || "" }, f.duplicate ? `Already filed as ${f.tag}: ${f.path}` : `📁 ${f.path}`,
      f.invoice_check ? el("span", { class: `chip ${f.invoice_check.status === "verified" ? "good" : f.invoice_check.status === "mismatch" ? "bad" : "warn"}` },
        f.invoice_check.status === "verified" ? "✓ totals checked" : f.invoice_check.status === "mismatch" ? "⚠ totals differ" : "⚠ totals incomplete") : null,
      f.new_folder ? el("span", { class: "muted" }, " new folder") : null);
    const upload = async (files) => {
      if (!files.length) return;
      zone.classList.add("over");
      for (const [i, f] of files.entries()) {
        label.textContent = `Filing ${i + 1} of ${files.length}: ${f.name}…`;
        const form = new FormData();
        form.append("files", f);
        // A phone photo is 12 MP; the vision model reads a 1600 px copy, the vault keeps the original.
        form.append("previews", f.type.startsWith("image/") ? await downscale(f, 1600).catch(() => "") : "");
        try {
          const r = await api(base, { method: "POST", body: form });
          log.prepend(...r.filed.map(filedChip),
            ...Object.entries(r.errors).map(([n, msg]) => el("span", { class: "chip bad", title: msg }, `⚠ ${n}: ${msg}`)));
        } catch (e) {
          log.prepend(el("span", { class: "chip bad", title: e.message }, `⚠ ${f.name}: ${e.message}`));
        }
      }
      zone.classList.remove("over");
      label.textContent = "Drop invoices, photos or paperwork here";
      refresh().catch(() => {});
    };

    zone.addEventListener("click", () => input.click());
    zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
    input.addEventListener("change", () => { upload([...input.files]); input.value = ""; });
    zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
    zone.addEventListener("dragleave", () => zone.classList.remove("over"));
    zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); upload([...e.dataTransfer.files]); });

    root.append(zone, inboxLine, log, due, library);
    $("#input").placeholder = "Ask, e.g. “Find the invoice for the washing machine I bought last year” or “What is due soon?”";
    refresh().catch(() => {});
    // Files dropped into the inbox folder are filed by the server: look every few seconds while this page shows the vault.
    const poll = setInterval(async () => {
      if (!root.isConnected || state.app.name !== app.name) { clearInterval(poll); return; }
      if (document.hidden) return;
      try {
        const { documents, inbox } = await api(base);
        if (JSON.stringify([documents.map((d) => d.id), inbox && inbox.recent[0], inbox && inbox.waiting]) !== seen) refresh();
      } catch { /* the health banner reports a dead server */ }
    }, 4000);
  },
  collect() {
    if (!$("#input").value.trim()) throw new Error("Type what you are looking for.");
    return {};
  },
};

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
  const mono = (await off.startRendering()).getChannelData(0);
  return encodeWav(mono, rate);
}

// 16-bit PCM WAV from float samples in [-1, 1].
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

// 🖥 The browser asks which screen, window or tab to share; one frame is drawn to a PNG and every track is
// stopped at once, so the "sharing" indicator goes away and nothing keeps watching the screen.
async function grabScreen() {
  const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
  try {
    const video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;
    await video.play();
    const frame = video.requestVideoFrameCallback ? new Promise((r) => video.requestVideoFrameCallback(r)) : null;
    await Promise.race([frame, new Promise((r) => setTimeout(r, 500))].filter(Boolean));
    if (!video.videoWidth) throw new Error("The shared screen sent no picture.");
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    const blob = await new Promise((r) => canvas.toBlob(r, "image/png"));
    return new File([blob], "screen.png", { type: "image/png" });
  } finally {
    stream.getTracks().forEach((t) => t.stop());
  }
}

// Resize big photos before upload: a 12 MP phone photo is slow for a 4B vision model and adds nothing.
function downscale(file, maxSide = 1280) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(img.src);
      resolve(canvas.toDataURL("image/jpeg", 0.88));
    };
    img.onerror = () => reject(new Error(`Could not read ${file.name} as an image.`));
    img.src = URL.createObjectURL(file);
  });
}
function widget() { return UI[state.app.ui] || UI.text; }
const SESSION_WIDGETS = new Set(["docs", "table"]); // widgets that list what was uploaded in the open session

// ---------- result rendering ----------
// Buttons under a picture, each run on this machine and shown as a new picture below it:
// ✂ Cut out (kit/cutout.py, on a checkerboard), 🙈 Blur faces (kit/faces.py) and ✏️ Edit (kit/edit.py), which first
// asks what to change.
const PICTURE_ACTIONS = [
  { path: "/api/cutout", label: "✂ Cut out", busy: "✂ Cutting…", title: "Remove the background (IS-Net, on this machine)",
    suffix: "cutout", alt: "background removed", cls: "cutout", done: (r) => `✂ done in ${(r.ms / 1000).toFixed(1)} s` },
  { path: "/api/faces", label: "🙈 Blur faces", busy: "🙈 Looking…", title: "Pixelate every face, to share it (YuNet, on this machine)",
    suffix: "faces-blurred", alt: "faces pixelated", cls: "",
    done: (r) => (r.faces ? `🙈 ${r.faces} face${r.faces === 1 ? "" : "s"} blurred` : "🙈 no faces found"),
    keep: (r) => r.faces > 0 },
  { path: "/api/edit", label: "✏️ Edit", busy: "✏️ Editing… (about a minute)", title: "Change the picture as you say (the edit model, on this machine)",
    suffix: "edited", alt: "edited", cls: "", ask: "What should change? e.g. make the sky purple",
    done: (r) => `✏️ done in ${Math.round(r.ms / 1000)} s` },
];
const actionReady = {}; // path -> promise: is its model installed? (asked once)
const postImage = (path, image, extra = {}) => api(path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ image, ...extra }),
});
// A one-line question under the buttons (✏️ Edit: what to change). Resolves with the text, or null when cancelled.
function askInline(where, placeholder) {
  return new Promise((resolve) => {
    const input = el("input", { type: "text", placeholder, "aria-label": placeholder, maxlength: "500" });
    const go = el("button", { type: "submit" }, "Go");
    const cancel = el("button", { type: "button", class: "ghost" }, "Cancel");
    const form = el("form", { class: "ask-inline" }, input, go, cancel);
    const finish = (value) => { form.remove(); resolve(value); };
    form.addEventListener("submit", (e) => { e.preventDefault(); if (input.value.trim()) finish(input.value.trim()); });
    cancel.addEventListener("click", () => finish(null));
    input.addEventListener("keydown", (e) => { if (e.key === "Escape") finish(null); });
    where.append(form);
    input.focus();
  });
}
function pictureFigure(b64, name, alt) {
  const src = `data:image/png;base64,${b64}`;
  const links = el("div", { class: "pic-actions" },
    el("a", { class: "muted hint", href: src, download: `${name}.png` }, "Download PNG"));
  const fig = el("figure", { class: "gen-figure" }, el("img", { class: "gen-image", src, alt }), links);
  for (const a of PICTURE_ACTIONS) {
    actionReady[a.path] ||= api(a.path).then((s) => s.available).catch(() => false);
    const btn = el("button", { type: "button", class: "secondary cut-btn", title: a.title, hidden: "" }, a.label);
    links.append(btn); // in a fixed order, shown once the model is known to be there
    actionReady[a.path].then((ok) => { btn.hidden = !ok; });
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      const prompt = a.ask ? await askInline(links, a.ask) : null;
      if (a.ask && !prompt) { btn.disabled = false; return; }
      btn.textContent = a.busy;
      try {
        const r = await postImage(a.path, src, prompt ? { prompt } : {});
        if (!a.keep || a.keep(r)) {
          const out = pictureFigure(r.image_b64, `${name}-${a.suffix}`, `${alt}, ${a.alt}`);
          if (a.cls) out.classList.add(a.cls);
          if (prompt) out.querySelector(".pic-actions").prepend(el("span", { class: "muted hint" }, `${a.done(r)}: “${prompt}” · `));
          fig.after(out);
        }
        btn.textContent = a.ask ? "✏️ Edit again" : a.done(r);
        btn.disabled = Boolean(!a.ask);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = a.label;
        btn.title = `Could not do it: ${e.message}`;
        links.append(el("span", { class: "muted hint" }, ` ${e.message}`));
      }
    });
  }
  return fig;
}

// Renders `data` from the capability. Later tasks register renderers (tables, steps, images).
const DATA_RENDERERS = [
  // imagegen (any app): show the generated PNG, with a download link and ✂.
  (root, data) => {
    if (typeof data.image_b64 !== "string") return false;
    root.append(pictureFigure(data.image_b64, "image", "Generated image"));
    return true;
  },
  // docs / grounded: the excerpts the answer was built from (grounded: how the reference reached the model).
  (root, data) => {
    if (!Array.isArray(data.sources)) return false;
    const ref = data.reference;
    const how = data.grounding === "cag"
      ? el("span", { class: "chip", title: "Cache-augmented: the whole reference is in the prompt; Lemonade reuses its KV cache" },
        `CAG · whole reference (${ref.sections} sections, ~${ref.tokens_estimate} tokens)`)
      : data.grounding === "rag"
        ? el("span", { class: "chip", title: "Retrieval-augmented: the most similar sections were looked up" },
          `RAG · ${ref.used} of ${ref.sections} sections retrieved`)
        : null;
    const label = (s) => (s.page ? `${s.file} p.${s.page}` : s.file);
    const reranked = data.ranked_by && data.ranked_by !== "similarity";
    const tip = (s) => [s.source_file, s.score != null ? `${reranked ? "relevance" : "similarity"} ${s.score}` : "", s.cited === false ? "not cited" : ""].filter(Boolean).join(" · ");
    root.append(el("div", { class: "chips" },
      how,
      el("span", { class: "muted hint", title: reranked ? `Ordered by the reranker (${data.ranked_by})` : "" },
        data.grounding === "cag" ? "Cited:" : reranked ? "Sources (reranked):" : "Sources:"),
      ...data.sources.map((s) => el("span", { class: `chip${s.cited === false ? " dim" : ""}`, title: tip(s) }, label(s))),
      data.sources.length ? null : el("span", { class: "muted hint" }, "none")));
    return true;
  },
  // vault: the documents the answer names (links to the files) and the passages it was found in.
  (root, data) => {
    if (!Array.isArray(data.passages)) return false;
    const where = (p) => [p.date || "no date", p.path, p.page ? `p.${p.page}` : ""].filter(Boolean).join(" · ");
    const matched = (p) => p.match === "reference" ? `Exact reference${p.matched?.length ? ` · ${p.matched.join(", ")}` : ""}`
      : p.match === "keyword" ? `Words${p.matched?.length ? ` · ${p.matched.join(", ")}` : ""}`
        : "Meaning";
    const quote = (p) => el("blockquote", { class: "passage" },
      el("a", { href: p.url, target: "_blank", rel: "noopener" }, `${p.tag} ${p.title}`),
      el("span", { class: "muted" }, ` ${where(p)}`),
      el("span", { class: "chip", title: "How this passage matched your search" }, matched(p)),
      p.flagged ? el("span", { class: "chip bad", title: "This document contains text that tries to instruct an AI. The model was told to treat it as data." }, " ⚠ injection") : null,
      el("p", {}, p.text));
    const cited = data.passages.filter((p) => p.cited);
    const other = data.passages.filter((p) => !p.cited);
    root.append(...[
      data.documents.length
        ? el("div", { class: "chips files" }, el("span", { class: "muted hint" }, "Documents:"),
            ...data.documents.map((d) => el("a", { class: "chip file", href: d.url, target: "_blank", rel: "noopener", title: d.summary },
              `📄 ${d.tag} ${d.title}`, el("span", { class: "muted" }, ` ${d.date || ""}`))))
        : null,
      ...cited.map(quote),
      other.length
        ? el("details", { class: "more" }, el("summary", { class: "muted hint" }, `${other.length} other match${other.length === 1 ? "" : "es"}`), ...other.map(quote))
        : null,
    ].filter(Boolean));
    return true;
  },
  // data (Data Desk): the SQL that ran, a bar chart for label + number results, and the rows.
  (root, data) => {
    if (typeof data.sql !== "string") return false;
    const guardChip = el("span", { class: data.blocked ? "chip bad" : "chip",
      title: data.blocked ? `SQLite refused it: ${data.blocked}` : "Ran inside a read-only SQLite authorizer" },
    data.blocked ? `🛡 blocked by ${data.engine === "gaia" ? "GAIA" : "the kit"}'s read-only guard`
      : `🛡 read-only · ${data.engine === "gaia" ? "GAIA" : "kit"}`);
    const fmt = (v) => (typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 })) : cell(v));
    const parts = [
      el("div", { class: "chips" }, guardChip,
        data.rows ? el("span", { class: "chip" }, `${data.row_count}${data.truncated ? "+" : ""} row${data.row_count === 1 ? "" : "s"}`) : null,
        data.fixed ? el("span", { class: "chip", title: "SQLite rejected the first query; the model fixed it once" }, "query repaired") : null),
      el("details", { class: "sql", open: "" }, el("summary", { class: "muted hint" }, "SQL"), el("pre", {}, data.sql)),
    ];
    if (data.chart?.type === "line" && data.rows) {
      parts.push(lineChart(data.rows, data.chart.x, data.chart.y, fmt));
    } else if (data.chart && data.rows) {
      const { x, y } = data.chart;
      const max = Math.max(...data.rows.map((r) => Math.abs(r[y] || 0)), 1);
      parts.push(el("div", { class: "bars", role: "img", "aria-label": `${y} by ${x}` }, data.rows.map((r) =>
        el("div", { class: "bar-row" }, el("span", { class: "bar-label" }, cell(r[x])),
          el("span", { class: "bar-track" }, el("span", { class: "bar-fill", style: `width:${(Math.abs(r[y] || 0) / max) * 100}%` })),
          el("span", { class: "bar-value" }, fmt(r[y]))))));
    }
    if (data.rows && data.rows.length) {
      const shown = data.rows.slice(0, 50);
      parts.push(el("div", { class: "table-wrap" }, el("table", {},
        el("thead", {}, el("tr", {}, data.columns.map((c) => el("th", {}, c)))),
        el("tbody", {}, shown.map((r) => el("tr", {}, data.columns.map((c) => el("td", {}, fmt(r[c])))))))));
      if (data.rows.length > shown.length || data.truncated) {
        parts.push(el("p", { class: "muted hint" }, `Showing ${shown.length} of ${data.row_count}${data.truncated ? "+" : ""} rows.`));
      }
    }
    root.append(...parts.filter(Boolean));
    return true;
  },
  // agent: the tool calls it made, in order, and which backend ran them.
  (root, data) => {
    if (!Array.isArray(data.steps)) return false;
    const fmtArgs = (args) => Object.entries(args || {}).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ");
    const short = (s) => (s.length > 160 ? `${s.slice(0, 160)}…` : s);
    const images = Array.isArray(data.images) ? data.images : []; // 🛠 make_image
    root.append(...[
      ...images.map((b64, i) => {
        const fig = pictureFigure(b64, `image-${i + 1}`, `Picture ${i + 1} from the tools`);
        if ((data.cutouts || []).includes(i)) fig.classList.add("cutout"); // ✂ cut_out: show the transparency
        return fig;
      }),
      el("div", { class: "chips" },
        data.toolbox ? el("span", { class: "chip", title: `Tools offered: ${data.toolbox.join(", ")}` }, "🛠 tools on") : null,
        el("span", { class: "chip" }, `backend: ${data.backend}`),
        el("span", { class: "chip" }, `${data.steps.length} tool call${data.steps.length === 1 ? "" : "s"}`),
        data.max_steps_reached ? el("span", { class: "chip bad" }, "step limit reached") : null),
      data.fallback_reason ? el("p", { class: "muted hint" }, `GAIA fallback: ${data.fallback_reason}`) : null,
      data.steps.length
        ? el("ol", { class: "steps" }, data.steps.map((s) =>
            el("li", { class: String(s.result).startsWith("error:") ? "bad" : "" },
              el("code", {}, `${s.tool}(${fmtArgs(s.args)})`), " → ", short(String(s.result)))))
        : null,
    ].filter(Boolean)); // DOM append() would print a null as the text "null"
    return true;
  },
  // Model reply that wasn't valid JSON: say so and show it raw.
  (root, data) => {
    if (!data.parse_error) return false;
    root.append(el("p", { class: "muted" }, "⚠ The model's reply was not valid JSON. Raw reply:"), el("pre", {}, data.raw));
    return true;
  },
  // Any other JSON object: scalars as key/value rows, lists of objects as tables, lists of strings as bullets.
  (root, data) => {
    root.append(jsonView(data));
    return true;
  },
];

function cell(v) {
  if (v == null) return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function jsonView(data) {
  const wrap = el("div");
  const rows = [];
  for (const [k, v] of Object.entries(data)) {
    if (k === "summary") continue; // already shown as the answer text
    if (Array.isArray(v) && v.length && v.every((x) => x && typeof x === "object" && !Array.isArray(x))) {
      const cols = [...new Set(v.flatMap(Object.keys))];
      wrap.append(el("h2", {}, k.replace(/_/g, " ")),
        el("table", {}, el("thead", {}, el("tr", {}, cols.map((c) => el("th", {}, c)))),
          el("tbody", {}, v.map((row) => el("tr", {}, cols.map((c) => el("td", {}, cell(row[c]))))))));
    } else if (Array.isArray(v)) {
      wrap.append(el("h2", {}, k.replace(/_/g, " ")), v.length ? el("ol", {}, v.map((x) => el("li", {}, cell(x)))) : el("p", { class: "muted" }, "none"));
    } else {
      rows.push(el("tr", {}, el("th", {}, k.replace(/_/g, " ")), el("td", {}, cell(v))));
    }
  }
  if (rows.length) wrap.prepend(el("table", {}, el("tbody", {}, rows)));
  return wrap;
}
// Files the run created or changed (agent sandbox): one link each, opened in a new tab.
function fileLinks(files) {
  const kb = (n) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} kB`);
  return el("div", { class: "chips files" },
    el("span", { class: "muted hint" }, "Files:"),
    ...files.map((f) => el("a", { class: "chip file", href: f.url, target: "_blank", rel: "noopener", title: `${f.status} · ${kb(f.size)}` },
      `📄 ${f.path}`, el("span", { class: "muted" }, f.status === "created" ? " new" : " changed"))));
}

function renderData(container, data) {
  container.replaceChildren();
  if (!data || !Object.keys(data).length) return;
  if (Array.isArray(data.files)) {
    const { files, ...rest } = data;
    if (files.length) container.append(fileLinks(files));
    data = rest;
    if (!Object.keys(data).length) return;
  }
  for (const r of DATA_RENDERERS) if (r(container, data)) return;
  container.append(el("pre", {}, JSON.stringify(data, null, 2)));
}

// Data Desk: a number over time (rows in the query's order) as one line. Axis text stays in the text colours, the
// line in --brand; hover a point (or focus it) for its exact value.
function lineChart(rows, x, y, fmt) {
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs, ...kids) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    n.append(...kids);
    return n;
  };
  const W = 640, H = 220, L = 56, R = 12, T = 12, B = 28;
  const values = rows.map((r) => (typeof r[y] === "number" ? r[y] : null));
  const nums = values.filter((v) => v != null);
  let lo = Math.min(0, ...nums), hi = Math.max(...nums);
  if (hi === lo) hi = lo + 1;
  const px = (i) => L + (rows.length === 1 ? 0 : (i * (W - L - R)) / (rows.length - 1));
  const py = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
  let d = "";
  values.forEach((v, i) => { if (v != null) d += `${d && values[i - 1] != null ? "L" : "M"}${px(i).toFixed(1)},${py(v).toFixed(1)}`; });
  const grid = [lo, (lo + hi) / 2, hi].map((v) => [
    svgEl("line", { x1: L, x2: W - R, y1: py(v), y2: py(v), class: "grid" }),
    svgEl("text", { x: L - 6, y: py(v) + 4, "text-anchor": "end" }, fmt(Math.round(v * 100) / 100)),
  ]).flat();
  const label = (i, anchor) => svgEl("text", { x: px(i), y: H - 8, "text-anchor": anchor }, String(rows[i][x]));
  const points = values.map((v, i) => (v == null ? null : svgEl("circle", { cx: px(i), cy: py(v), r: 4, tabindex: "0" },
    svgEl("title", {}, `${rows[i][x]}: ${fmt(v)}`)))).filter(Boolean);
  return el("figure", { class: "line-chart" },
    svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${y} over ${x}, ${rows.length} points` },
      ...grid, svgEl("path", { d, class: "line" }), ...(rows.length <= 60 ? points : []),
      label(0, "start"), label(rows.length - 1, "end")),
    el("figcaption", { class: "muted hint" }, `${y} by ${x} · hover a point for its value · the table below has every row`));
}

function addResultCard(question) {
  const card = $("#result-tpl").content.firstElementChild.cloneNode(true);
  card.classList.add("pending");
  card.querySelector(".question").textContent = question;
  card.querySelector(".answer").textContent = "Thinking…";
  $("#results").prepend(card);
  return card;
}

// 🩹 Fix it under a ▶ Run that failed: ask again with the code and the end of the error.
function fixCode(code, error) {
  $("#input").value = `This Python code fails with:\n${error}\n\nFix it:\n\`\`\`python\n${code}\n\`\`\``;
  $("#run-form").requestSubmit();
}

// The transcript by speaker: one line per turn, each speaker in their own colour (and named, never colour alone).
function turnsView(turns) {
  const stamp = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  return el("details", { class: "turns", open: "" },
    el("summary", { class: "muted hint" }, "Transcript by speaker"),
    ...turns.map((t) => el("p", { class: "turn" },
      el("span", { class: `chip speaker s${t.speaker % 6}` }, `Speaker ${t.speaker + 1}`),
      el("span", { class: "muted hint" }, ` ${stamp(t.start)} `), t.text)));
}

function fillResult(card, r) {
  card.classList.remove("pending");
  if (r.turns) {
    const people = new Set(r.turns.map((t) => t.speaker)).size;
    card.querySelector(".question").textContent = `🎙 ${people} speakers, ${r.turns.length} turns`;
  } else if (r.transcript) card.querySelector(".question").textContent = `🎙 “${r.transcript}”`;
  card.querySelector(".answer").textContent = r.text;
  renderData(card.querySelector(".data"), r.data);
  if (r.turns) card.querySelector(".data").append(turnsView(r.turns)); // who said what (kit/diarize.py)
  else if (r.diarize_note) card.querySelector(".data").append(el("p", { class: "muted hint" }, `👥 ${r.diarize_note}`));
  KitRun.attach(card.querySelector(".data"), r.text, fixCode); // ▶ Run under Python code (web/run.js)
  KitDiagrams.attach(card.querySelector(".answer"), card.querySelector(".data"), r.text); // ```mermaid, $$ math
  if (r.audio_b64) {
    const player = el("audio", { controls: "", autoplay: "", src: `data:audio/wav;base64,${r.audio_b64}` });
    card.querySelector(".data").prepend(player);
  } else if (r.tts_error) {
    card.querySelector(".data").prepend(el("p", { class: "muted" }, `🔇 No spoken reply: ${r.tts_error}`));
  }
  const bits = [r.model, `${(r.ms / 1000).toFixed(1)} s`];
  if (r.ttft_s != null) bits.push(`first token ${r.ttft_s.toFixed(2)} s`);
  if (r.tokens != null) bits.push(`${r.tokens} tokens`);
  // Lemonade's decode speed when it reports one (the usual benchmark number), else output tokens per wall second.
  const tps = r.decode_tokens_per_s ?? r.tokens_per_s;
  if (tps != null) bits.push(`${tps} tok/s`);
  if (r.cached_tokens) bits.push(`${r.cached_tokens} prompt tokens cached`);
  const meta = card.querySelector(".meta");
  meta.replaceChildren(
    ...(r.device ? [el("span", { class: `device ${r.device.toLowerCase()}`, title: `Lemonade ran ${r.model} on the ${r.device}${r.backend ? ` with ${r.backend}` : ""}` },
      r.backend ? `${r.device} · ${r.backend}` : r.device), " "] : []),
    // Lemonade's router picked the model: say which rule did (settings page → Router explains the rules).
    ...(r.route ? [el("span", { class: "chip route", title: `Lemonade's router (${r.route.router}) sent this prompt to ${r.route.model}` },
      `↪ ${r.route.rule}`), " "] : []),
    // The answer was held to the prompt's JSON schema (prompts/<name>.schema.json) while it was generated.
    ...(r.schema ? [el("span", { class: "chip", title: r.schema === "enforced"
      ? "Lemonade held the answer to this prompt's JSON schema, so it always parses"
      : "This model's backend refused the JSON schema; the answer was parsed as usual" },
      r.schema === "enforced" ? "{ } schema" : "{ } schema off"), " "] : []),
    bits.join(" · "));
  if (r.text && !r.audio_b64) meta.append(listenButton(r.text));
  meta.title = r.decode_tokens_per_s != null
    ? `tok/s: generation speed reported by Lemonade. Wall clock incl. reading the prompt: ${r.tokens_per_s ?? "?"} tok/s`
    : "tok/s: output tokens per second of wall time, incl. reading the prompt";
}

// ---------- hardware: where the models run (Lemonade's view of this machine) ----------
async function setupHardware() {
  let hw;
  try { hw = await api("/api/hardware"); } catch { return; }
  if (!hw.lemonade) return;
  const accel = hw.devices.filter((d) => d.available && d.label !== "CPU").map((d) => d.label);
  const chip = $("#hw-chip");
  chip.textContent = `⚡ ${hw.processor || "this machine"}${accel.length ? ` · ${[...new Set(accel)].join(" + ")}` : " · CPU"}`;
  chip.hidden = false;
  chip.addEventListener("click", async () => {
    try { hw = await api("/api/hardware"); } catch { /* keep the last answer */ }
    const pct = (u) => (u == null ? "" : ` · ${Math.round(u * 100)}% busy`);
    $("#hw-body").replaceChildren(
      el("p", { class: "muted hint" }, [hw.processor, hw.memory, hw.os].filter(Boolean).join(" · ")),
      el("table", {}, el("tbody", {}, hw.devices.map((d) => el("tr", { class: d.available ? "" : "dim" },
        el("th", {}, d.label), el("td", {}, d.available
          ? `${d.name}${d.vram_gb ? ` · ${d.vram_gb} GB` : ""}${pct(d.utilization)}`
          : `not available: ${d.note}`))))),
      el("h3", {}, "Models in memory"),
      hw.loaded.length
        ? el("table", {}, el("tbody", {}, hw.loaded.map((m) => el("tr", {},
            el("td", {}, el("span", { class: `device ${(m.device || "").toLowerCase()}` }, m.device || "?")),
            el("td", {}, m.model), el("td", { class: "muted" }, `${m.type} · ${m.backend}`)))))
        : el("p", { class: "muted" }, "None loaded yet: the first question loads its model."));
    $("#hw-dialog").showModal();
  });
  $("#hw-close").addEventListener("click", () => $("#hw-dialog").close());
}

function failResult(card, message) {
  card.classList.remove("pending");
  card.classList.add("error");
  card.querySelector(".answer").textContent = message;
}

// ---------- app selection ----------
function selectApp(name, sessionToOpen = null) {
  state.app = state.apps.find((a) => a.name === name) || state.apps[0];
  if (!state.app) return;
  $("#app-select").value = state.app.name;
  $("#app-title").textContent = state.app.title;
  $("#app-desc").textContent = state.app.description;
  document.title = `${state.app.title} · Hand Picked`;

  const ps = $("#prompt-select");
  ps.replaceChildren(...state.app.prompts.map((p) => el("option", { value: p }, p)));
  ps.value = state.app.prompts.includes("system") ? "system" : state.app.prompts[0];

  state.session = null;
  $("#results").replaceChildren();
  mountWidget();
  setUrl();
  loadModels();
  loadToolbox();
  if (sessionToOpen) openSession(sessionToOpen).catch(() => newSession());
  else refreshSessions();
}

// ---------- 🛠 Tools (kit/toolbox.py): the model may call shared tools; on/off is remembered per app ----------
const toolsKey = () => `lk-tools:${state.app.name}`;
function readStore(key) { try { return localStorage.getItem(key); } catch { return null; } }
function writeStore(key, value) { try { localStorage.setItem(key, value); } catch { /* private mode */ } }
const toolsOn = () => Boolean(state.toolbox && state.toolbox.available && readStore(toolsKey()) === "on");

async function loadToolbox() {
  const app = state.app;
  state.toolbox = null;
  showTools();
  try {
    const info = await api(appUrl("/toolbox"));
    if (state.app === app) state.toolbox = info;
  } catch { /* no switch */ }
  showTools();
}

function showTools() {
  const btn = $("#tools-btn");
  const info = state.toolbox;
  btn.hidden = !(info && info.available);
  const on = toolsOn();
  btn.setAttribute("aria-pressed", String(on));
  btn.classList.toggle("on", on);
  const line = $("#tools-line");
  line.hidden = !on;
  if (!on) return;
  const always = info.tools.filter((t) => !t.needs).map((t) => t.name);
  const when = info.tools.filter((t) => t.needs).map((t) => `${t.name} with ${t.needs}`);
  line.replaceChildren(
    `🛠 The model may call: ${always.join(", ")}${info.own_tools ? ", this app's own tools" : ""}` +
      `${when.length ? `; ${when.join("; ")}` : ""}.`,
    info.notes.length ? " " : "",
    info.notes.length ? el("button", { type: "button", class: "linkish", title: info.notes.join("\n") }, `${info.notes.length} saved note${info.notes.length === 1 ? "" : "s"} · forget`) : "");
  const forget = line.querySelector("button");
  if (forget) forget.addEventListener("click", async () => {
    if (!confirm(`Forget ${info.notes.length} saved note(s) for ${state.app.title}?`)) return;
    await api(appUrl("/memory"), { method: "DELETE" }).catch(() => {});
    loadToolbox();
  });
}

$("#tools-btn").addEventListener("click", () => {
  writeStore(toolsKey(), toolsOn() ? "off" : "on");
  showTools();
});

function mountWidget() {
  $("#extra-inputs").replaceChildren();
  $("#input").placeholder = handsFree() ? "Type, or press 🎙 and say what happened…" : "Type your question…";
  $("#mic").hidden = state.app.ui === "audio"; // that widget records itself
  $("#hint").textContent = idleHint();
  widget().mount($("#extra-inputs"), state.app);
}

function setUrl() {
  const url = new URL(location.href);
  url.searchParams.set("app", state.app.name);
  if (state.session) url.searchParams.set("session", state.session.id);
  else url.searchParams.delete("session");
  history.replaceState(null, "", url);
  $("#export-session").hidden = !state.session;
}

async function loadApps() {
  const body = await api("/api/apps");
  state.apps = body.apps;
  $("#app-select").replaceChildren(...state.apps.map((a) => el("option", { value: a.name }, a.title)));
  const params = new URL(location.href).searchParams;
  // Hand Picked has its own front door: a fresh visit to / opens it. A link from another page (it has a referrer)
  // or ?app= still shows this page.
  if (body.default === "homebase" && !params.has("app") && !params.has("session") && !document.referrer) {
    location.replace("/homebase.html");
    return;
  }
  selectApp(params.get("app") || body.default, params.get("session"));
}

// ---------- sessions ----------
// Every question and answer is saved per app (runs/sessions/<app>/<id>.json); each session keeps its own model.
const appUrl = (path = "") => `/api/apps/${encodeURIComponent(state.app.name)}${path}`;
const sessionId = () => (state.session ? state.session.id : "default");
const shortModel = (m) => (m ? m.replace(/-GGUF$/, "") : "default");

function ago(ts) {
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (!(s >= 0)) return ts;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts).toLocaleDateString();
}

// The model picker lists downloaded models that fit this app; "" means the profile's default.
async function loadModels() {
  let r;
  try { r = await api(appUrl("/models")); } catch { r = { default: null, models: [] }; }
  const keep = $("#model-select").value;
  $("#model-select").replaceChildren(
    el("option", { value: "" }, `default · ${shortModel(r.default)}`),
    ...r.models.filter((m) => m !== r.default).map((m) => el("option", { value: m }, shortModel(m))));
  showModel(state.session ? state.session.model : keep);
}

function showModel(model) {
  const sel = $("#model-select");
  if (model && ![...sel.options].some((o) => o.value === model)) {
    sel.append(el("option", { value: model }, `${shortModel(model)} (not downloaded)`));
  }
  sel.value = model || "";
}

async function refreshSessions() {
  const { sessions } = await api(appUrl("/sessions"));
  const current = state.session && state.session.id;
  $("#session-list").replaceChildren(...sessions.map((s) => {
    const open = () => openSession(s.id).catch((e) => failResult(addResultCard("Opening session"), e.message));
    return el("li", {
      class: `session${s.id === current ? " on" : ""}`, tabindex: "0", role: "button", title: s.title,
      onclick: open, onkeydown: (e) => { if (e.key === "Enter") open(); },
    },
    el("div", { class: "s-main" },
      el("div", { class: "s-title" }, s.title || "(new session)"),
      el("div", { class: "s-sub muted" }, `${ago(s.updated)} · ${s.count} msg · ${shortModel(s.model)}`)),
    el("button", {
      type: "button", class: "s-del", title: "Delete session", "aria-label": `Delete session ${s.title}`,
      onclick: (e) => { e.stopPropagation(); deleteSession(s); },
    }, "×"));
  }));
}

async function openSession(id) {
  const s = await api(appUrl(`/sessions/${encodeURIComponent(id)}`));
  state.session = s;
  $("#results").replaceChildren();
  for (const m of s.messages) {
    const q = m.input || (m.had_image ? `📷 photo (${m.prompt})` : `(${m.prompt})`);
    fillResult(addResultCard(q), m);
  }
  showModel(s.model);
  if (SESSION_WIDGETS.has(state.app.ui)) mountWidget(); // the document / table list belongs to the session
  setUrl();
  refreshSessions();
}

function newSession() {
  state.session = null; // created on the first send, with the model picked now
  $("#results").replaceChildren();
  if (SESSION_WIDGETS.has(state.app.ui)) mountWidget();
  setUrl();
  refreshSessions();
  $("#input").focus();
}

async function ensureSession() {
  if (!state.session) {
    state.session = await api(appUrl("/sessions"), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ model: $("#model-select").value || null }),
    });
    setUrl();
  }
  return state.session.id;
}

async function deleteSession(s) {
  if (!confirm(`Delete the session “${s.title || "new session"}” and its history?`)) return;
  await api(appUrl(`/sessions/${encodeURIComponent(s.id)}`), { method: "DELETE" });
  if (state.session && state.session.id === s.id) newSession();
  else refreshSessions();
}

$("#model-select").addEventListener("change", async (e) => {
  if (!state.session) return; // a new session takes the picked model when it is created
  state.session = { ...state.session, ...(await api(appUrl(`/sessions/${state.session.id}`), {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: e.target.value || null }),
  })) };
  refreshSessions();
});
$("#new-session").addEventListener("click", newSession);

// ---------- ⬇ export the open session as Markdown (everything stays in this browser) ----------
function sessionMarkdown(s) {
  const lines = [`# ${state.app.title}: ${s.title || "session"}`, "",
    `Session \`${s.id}\` · model ${s.model || "profile default"} · ${new Date().toLocaleString()} · Hand Picked, on this machine`, ""];
  for (const m of s.messages || []) {
    const q = m.input || (m.had_image ? `📷 photo (${m.prompt})` : `(${m.prompt})`);
    lines.push(`## ${q.replace(/\s+/g, " ").slice(0, 200)}`, "", m.text || "_(no text answer)_", "");
    const steps = (m.data && Array.isArray(m.data.steps)) ? m.data.steps : [];
    if (steps.length) {
      lines.push("Tool calls:", "", ...steps.map((st) => `- \`${st.tool}(${JSON.stringify(st.args || {})})\` → ${String(st.result).replace(/\s+/g, " ").slice(0, 200)}`), "");
    }
    const tps = m.decode_tokens_per_s ?? m.tokens_per_s;
    lines.push(`<sub>${[m.model, m.device, m.ms != null ? `${(m.ms / 1000).toFixed(1)} s` : null, tps != null ? `${tps} tok/s` : null].filter(Boolean).join(" · ")}</sub>`, "");
  }
  return `${lines.join("\n").trim()}\n`;
}

async function exportSession() {
  if (!state.session) return;
  const s = await api(appUrl(`/sessions/${encodeURIComponent(state.session.id)}`));
  const name = `${state.app.name}-${s.id}.md`;
  const a = el("a", { href: URL.createObjectURL(new Blob([sessionMarkdown(s)], { type: "text/markdown" })), download: name });
  document.body.append(a);
  a.click();
  a.remove();
}
$("#export-session").addEventListener("click", () => exportSession().catch((e) => alert(`Export failed: ${e.message}`)));

// ---------- ↻ the same question on another model, answered next to the first one ----------
function addRetry(card, body, answeredBy) {
  const options = [...$("#model-select").options].filter((o) => o.value && o.value !== answeredBy && !o.textContent.includes("not downloaded"));
  if (!options.length) return;
  const sel = el("select", { class: "retry", "aria-label": "Ask the same question with another model", title: "Same question, another model" },
    el("option", { value: "" }, "↻ another model…"), ...options.map((o) => el("option", { value: o.value }, o.textContent)));
  sel.addEventListener("change", async () => {
    const model = sel.value;
    sel.value = "";
    if (!model) return;
    const twin = addResultCard(`↻ ${card.querySelector(".question").textContent}`);
    twin.classList.add("retried");
    card.after(twin); // next to the first answer, not at the top
    try {
      const r = await api(appUrl("/run"), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ ...body, model }) });
      fillResult(twin, r);
      addRetry(twin, body, r.model);
      refreshSessions();
    } catch (e) {
      failResult(twin, e.message);
    }
  });
  card.querySelector(".meta").append(sel);
}

// ---------- ⌘K palette (web/common.js): this page's commands ----------
if (window.kitPalette) {
  window.kitPalette.provide(() => {
    if (!state.app) return [];
    const out = [{ title: "New session", hint: `start fresh in ${state.app.title}`, group: "Session", run: newSession },
      { title: "Focus the question box", hint: "/", group: "Page", run: () => $("#input").focus() }];
    if (state.session) out.push({ title: "Export this session as Markdown", hint: "questions, answers, tool calls", group: "Session", run: () => exportSession() });
    if (state.toolbox && state.toolbox.available) {
      out.push({ title: toolsOn() ? "Turn 🛠 Tools off" : "Turn 🛠 Tools on", hint: "let the model call the toolbox", group: "Tools", run: () => $("#tools-btn").click() });
    }
    const pick = (sel, value) => { sel.value = value; sel.dispatchEvent(new Event("change")); };
    for (const o of $("#model-select").options) {
      out.push({ title: `Model: ${o.textContent}`, hint: "for this session", group: "Model", run: () => pick($("#model-select"), o.value) });
    }
    for (const o of $("#prompt-select").options) {
      out.push({ title: `Prompt: ${o.value}`, hint: `apps/${state.app.name}/prompts/${o.value}.md`, group: "Prompt", run: () => pick($("#prompt-select"), o.value) });
    }
    return out;
  });
}

// ---------- live captions: the microphone streamed to Lemonade's realtime Whisper through the kit (kit/realtime.py) ----------
// Runs next to a MediaRecorder, never instead of it: if the socket can't open or fails, the recording is transcribed
// the old way, so nothing said is lost.
let realtimeInfo = null; // GET /api/realtime, asked once per page

function realtimeStatus() {
  realtimeInfo ||= api("/api/realtime").catch((e) => ({ available: false, reason: e.message }));
  return realtimeInfo;
}

// onText(textSoFar) is called on every partial and final sentence. Returns null when live captions can't start, else
// { model, stop() -> Promise<{ text, failed }> }.
async function liveCaptions(stream, onText) {
  const info = await realtimeStatus();
  if (!info.available || !window.AudioWorkletNode || !window.WebSocket) return null;
  let ctx;
  let ws;
  const queue = []; // audio captured before the socket is open: the first word is not lost
  try {
    ctx = new AudioContext();
    await ctx.audioWorklet.addModule("pcm16-worklet.js");
  } catch {
    ctx?.close();
    return null;
  }
  const src = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "pcm16");
  const mute = ctx.createGain();
  mute.gain.value = 0; // the graph must reach the speakers to run; silent so you don't hear yourself
  src.connect(node).connect(mute).connect(ctx.destination);
  node.port.onmessage = (e) => {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(e.data);
    else if (queue.length < 50) queue.push(e.data);
  };
  const finals = [];
  let partial = "";
  let failed = null;
  const text = () => [...finals, partial].filter(Boolean).join(" ");
  let finish;
  const done = new Promise((resolve) => { finish = resolve; });
  try {
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/realtime`);
    ws.binaryType = "arraybuffer";
    await new Promise((resolve, reject) => {
      ws.onopen = resolve;
      ws.onerror = () => reject(new Error("socket"));
      setTimeout(() => reject(new Error("timeout")), 4000);
    });
  } catch {
    ws?.close();
    src.disconnect();
    ctx.close();
    return null;
  }
  for (const frame of queue.splice(0)) ws.send(frame);
  ws.onmessage = (e) => {
    let m;
    try { m = JSON.parse(e.data); } catch { return; }
    if (m.type === "partial") partial = m.text;
    else if (m.type === "final") { if (m.text) finals.push(m.text); partial = ""; }
    else if (m.type === "error") { failed = m.message; finish(); return; }
    else if (m.type === "done") { finish(); return; }
    else return;
    onText(text());
  };
  ws.onclose = () => finish();
  return {
    model: info.model,
    async stop() {
      src.disconnect();
      node.port.onmessage = null;
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "stop" }));
      await Promise.race([done, new Promise((r) => setTimeout(r, 10000))]);
      ws.close();
      ctx.close();
      return { text: text(), failed };
    },
  };
}

// ---------- voice in every app: 🎙 dictate (Whisper) and 🔊 read answers aloud (kokoro), both on this machine ----------
// An app with `hands_free: true` (first-aid) sends as soon as the dictation is transcribed and reads the answer aloud.
const HINT = "⌘/Ctrl + Enter to send";
const handsFree = () => Boolean(state.app && state.app.options && state.app.options.hands_free);
const player = new Audio();
let dictation = null; // the recording in progress
let speaking = null; // the answer being read aloud: { stop() }

function idleHint() {
  return handsFree() ? `🎙 Hands-free: speak, it sends and reads the answer aloud · ${HINT}` : HINT;
}

async function dictate() {
  const btn = $("#mic");
  const hint = $("#hint");
  if (dictation) { dictation.recorder.stop(); return; }
  stopSpeaking();
  // Phones only let a page play sound it started from a tap: play silence now, the spoken answer reuses the player.
  player.src = URL.createObjectURL(encodeWav(new Float32Array(160), 16000));
  player.play().catch(() => {});
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    hint.textContent = "This browser can't record here. On a phone, open the kit with `python -m kit --lan` (https).";
    return;
  }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (e) { hint.textContent = `Microphone blocked (${e.name}). Allow it in the browser.`; return; }
  const chunks = [];
  const recorder = new MediaRecorder(stream);
  const box = $("#input");
  const before = box.value.trim(); // dictation is added after what was already typed
  const join = (t) => (before && t ? `${before} ${t}` : before || t);
  const t0 = Date.now();
  let live = null;
  const tick = () => {
    const how = live ? `words appear live (${live.model}, on this machine)` : "press ■ when done";
    hint.textContent = `● Listening ${((Date.now() - t0) / 1000).toFixed(0)} s · ${how}`;
  };
  dictation = { recorder, timer: setInterval(tick, 250) };
  tick();
  recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  const starting = liveCaptions(stream, (t) => { box.value = join(t); })
    .then((l) => { live = l; return l; }).catch(() => null);
  recorder.onstop = async () => {
    clearInterval(dictation.timer);
    dictation = null;
    btn.textContent = "🎙";
    btn.classList.remove("on");
    const caption = await starting;
    if (caption) {
      hint.textContent = "Finishing the last words…";
      const t1 = Date.now();
      const r = await caption.stop();
      stream.getTracks().forEach((t) => t.stop());
      if (r.text && !r.failed) {
        box.value = join(r.text);
        hint.textContent = `🎙 live captions · last words ${((Date.now() - t1) / 1000).toFixed(1)} s after stop · ${HINT}`;
        if (handsFree()) { state.speakNext = true; $("#run-form").requestSubmit(); }
        return;
      }
      box.value = before; // live captions failed or heard nothing: transcribe the whole recording instead
    }
    stream.getTracks().forEach((t) => t.stop());
    const blob = new Blob(chunks, { type: recorder.mimeType });
    if (blob.size < 1000) { hint.textContent = "Nothing was recorded. Check the microphone."; return; }
    hint.textContent = "Transcribing on this machine…";
    try {
      const form = new FormData();
      form.append("file", await toWav(blob), "question.wav");
      const r = await api(appUrl("/transcribe"), { method: "POST", body: form });
      if (!r.text) { hint.textContent = "No speech recognised. Try again, closer to the microphone."; return; }
      box.value = join(r.text);
      hint.textContent = `🎙 transcribed in ${(r.ms / 1000).toFixed(1)} s · ${HINT}`;
      if (handsFree()) { state.speakNext = true; $("#run-form").requestSubmit(); }
    } catch (e) {
      hint.textContent = `Could not transcribe: ${e.message}`;
    }
  };
  recorder.start();
  btn.textContent = "■";
  btn.classList.add("on");
}

// A sentence or two per piece: the first piece is spoken about a second after the answer arrives, the next one is
// made while the current one plays. Pieces that are only citations ([S3]) are skipped.
function speechChunks(text) {
  // Not after "2." of a numbered step, or the number is read at the end of the previous piece.
  const parts = text.split(/\n+|(?<=\D[.!?])\s+/).map((s) => s.trim())
    .filter((s) => s.replace(/\[S\d+[^\]]*\]/g, "").trim());
  const out = [];
  for (const p of parts) {
    if (out.length && out[out.length - 1].length + p.length < 140) out[out.length - 1] += ` ${p}`;
    else out.push(p);
  }
  return out;
}

function stopSpeaking() { if (speaking) speaking.stop(); }

async function speakText(text, btn) {
  stopSpeaking();
  const chunks = speechChunks(text);
  let stopped = false;
  const ctl = { stop() { stopped = true; player.pause(); } };
  speaking = ctl;
  btn.textContent = "■ Stop";
  btn.classList.add("on");
  const wav = (t) => fetch(appUrl("/speak"), {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text: t }),
  }).then(async (r) => {
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`);
    return URL.createObjectURL(await r.blob());
  });
  let next = chunks.length ? wav(chunks[0]) : null;
  try {
    for (let i = 0; i < chunks.length && !stopped; i++) {
      const url = await next;
      next = i + 1 < chunks.length ? wav(chunks[i + 1]) : null;
      next?.catch(() => {}); // a failure is reported when it is awaited
      if (stopped) break;
      player.src = url;
      // "pause" fires both at the end and on stop.
      await new Promise((resolve, reject) => {
        player.onpause = resolve;
        player.onerror = () => reject(new Error("the browser could not play the audio"));
        player.play().catch(reject);
      });
      URL.revokeObjectURL(url);
    }
    btn.title = "";
  } catch (e) {
    btn.title = `Could not read aloud: ${e.message}`;
    $("#hint").textContent = `🔇 Could not read aloud: ${e.message}`;
  } finally {
    if (speaking === ctl) speaking = null;
    btn.textContent = "🔊 Listen";
    btn.classList.remove("on");
  }
}

function listenButton(text) {
  const btn = el("button", { type: "button", class: "secondary listen", title: "Read aloud (kokoro, on this machine)" }, "🔊 Listen");
  btn.addEventListener("click", () => (btn.classList.contains("on") ? stopSpeaking() : speakText(text, btn)));
  return btn;
}

$("#mic").addEventListener("click", dictate);

// ---------- 👂 hands-free (web/handsfree.js): listens, sends each question when you stop talking, reads the answer ----
const WAKE_KEY = "lk-wake-word";
let ears = null; // the running hands-free session: { wake, stop() }

async function setupEars() {
  if (!(await KitHandsFree.available()) || !navigator.mediaDevices) return; // setup fetches the VAD (fetch_vendor.py)
  $("#ears").hidden = false;
  try {
    const w = await api("/api/wake");
    $("#wake-label").hidden = !w.available;
    $("#wake-label").title = `Only send a question that starts with “${w.phrase}” (openWakeWord, on this machine)`;
  } catch { /* no wake word: every question is sent */ }
  $("#wake-word").checked = readStore(WAKE_KEY) === "on";
}

async function toggleEars() {
  const btn = $("#ears");
  if (ears) {
    const running = ears;
    ears = null;
    btn.classList.remove("on");
    btn.setAttribute("aria-pressed", "false");
    await running.stop();
    $("#hint").textContent = idleHint();
    return;
  }
  stopSpeaking();
  // Phones only let a page play sound it started from a tap: play silence now, the spoken answers reuse the player.
  player.src = URL.createObjectURL(encodeWav(new Float32Array(160), 16000));
  player.play().catch(() => {});
  btn.disabled = true;
  $("#hint").textContent = "👂 Starting the microphone…";
  try {
    ears = await KitHandsFree.start({
      wake: !$("#wake-label").hidden && $("#wake-word").checked,
      onStatus: (t) => { if (ears) $("#hint").textContent = t; },
      onQuestion: askAloud,
    });
    btn.classList.add("on");
    btn.setAttribute("aria-pressed", "true");
  } catch (e) {
    ears = null;
    $("#hint").textContent = `👂 Hands-free could not start: ${e.message || e}`;
  } finally {
    btn.disabled = false;
  }
}

// One heard question: transcribe, send, read the answer aloud; hands-free listens again when this returns.
async function askAloud(audio, { wake }) {
  const hint = $("#hint");
  if ($("#send").disabled) return undefined; // a question is still running
  hint.textContent = "👂 Transcribing on this machine…";
  const form = new FormData();
  form.append("file", encodeWav(audio, 16000), "question.wav");
  let text;
  try {
    text = ((await api(appUrl("/transcribe"), { method: "POST", body: form })).text || "").trim();
  } catch (e) {
    hint.textContent = `Could not transcribe: ${e.message}`;
    return undefined;
  }
  if (wake) text = KitHandsFree.stripWake(text);
  if (!text) {
    hint.textContent = wake ? "👂 Yes? Ask your question…" : "👂 Didn't catch that. Try again";
    return wake ? "rearm" : undefined;
  }
  $("#input").value = text;
  state.speakNext = true;
  await send(new Event("submit", { cancelable: true }));
  while (speaking) await new Promise((r) => setTimeout(r, 200)); // don't listen to our own answer
  return undefined;
}

$("#ears").addEventListener("click", toggleEars);
$("#wake-word").addEventListener("change", async (e) => {
  writeStore(WAKE_KEY, e.target.checked ? "on" : "off");
  if (ears) { await toggleEars(); await toggleEars(); } // restart with the new choice
});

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
    const prompt = $("#prompt-select").value;
    const session = await ensureSession();
    const w = widget();
    const body = { input, prompt, session, ...extra, ...(toolsOn() ? { tools: true } : {}) };
    const own = w.submit && (await w.submit({ input, prompt })); // e.g. a recording: its own endpoint, no ↻
    const r = own || (await api(`/api/apps/${encodeURIComponent(state.app.name)}/run`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }));
    fillResult(card, r);
    if (!own) addRetry(card, body, r.model);
    if (r.data && Array.isArray(r.data.steps) && r.data.steps.some((s) => s.tool === "remember")) loadToolbox();
    $("#input").value = "";
    if (state.speakNext && r.text && !r.audio_b64) speakText(r.text, card.querySelector("button.listen"));
    refreshSessions();
  } catch (e) {
    failResult(card, e.message);
    checkHealth();
  } finally {
    btn.disabled = false;
    state.speakNext = false;
  }
}

$("#run-form").addEventListener("submit", send);
$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#run-form").requestSubmit();
});
$("#app-select").addEventListener("change", (e) => selectApp(e.target.value));

// ---------- LAN mode: QR codes to open the kit on a phone ----------
async function setupPhone() {
  let info;
  try { info = await api("/api/access"); } catch { return; }
  if (!info.lan) return;
  $("#phone-btn").hidden = false;
  $("#phone-btn").addEventListener("click", () => {
    const codes = info.urls.map((url, i) => {
      const box = el("figure", { class: "qr" });
      box.innerHTML = info.qr[i]; // SVG made by the server from its own URL, not user input
      box.append(el("figcaption", {}, el("code", {}, new URL(url).host)));
      return box;
    });
    $("#phone-codes").replaceChildren(...(codes.length ? codes
      : [el("p", {}, "No network address found. Set LOCALHACK_LAN_HOSTS to this computer's IP.")]));
    $("#phone-dialog").showModal();
  });
  $("#phone-close").addEventListener("click", () => $("#phone-dialog").close());
}

loadApps().catch((e) => failResult(addResultCard("Loading apps"), e.message));
setupPhone();
setupHardware();
setupEars();
checkHealth();
setInterval(checkHealth, 10000);
