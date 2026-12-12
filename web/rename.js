(() => {
  "use strict";
  // Rename review: proposals come from /api/rename (kit/rename.py). Decisions stay in this page until Apply;
  // the server renames only what was sent, never overwrites, and returns a batch id that Undo puts back.

  const $ = (id) => document.getElementById(id);
  const rowsEl = $("rows");
  let proposals = [];
  const decisions = new Map(); // id -> {choice, name?}
  let selected = 0;
  let lastBatch = null;

  async function api(path, body) {
    const opts = { mode: "same-origin", headers: { "Content-Type": "application/json" } };
    if (body !== undefined) Object.assign(opts, { method: "POST", body: JSON.stringify(body) });
    const r = await fetch(path, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `${r.status}`);
    return data;
  }

  function el(tag, props = {}, ...kids) {
    const n = Object.assign(document.createElement(tag), props);
    kids.forEach((k) => n.append(k));
    return n;
  }

  const label = { approve: "approve", edit: "rename as edited", reject: "keep the old name" };

  function visible() {
    const area = $("area").value;
    return proposals.filter((p) => !area || p.area === area);
  }

  function render() {
    const list = visible();
    selected = Math.min(selected, Math.max(0, list.length - 1));
    rowsEl.replaceChildren(...list.map((p, i) => {
      const d = decisions.get(p.id);
      const input = el("input", { value: d?.name || p.new, spellcheck: false });
      input.setAttribute("aria-label", `New name for ${p.old}`);
      input.addEventListener("input", () => {
        if (input.value.trim() && input.value !== p.new) decisions.set(p.id, { choice: "edit", name: input.value.trim() });
        else decisions.delete(p.id);
        summary();
        markCell.replaceChildren(mark(decisions.get(p.id)));
      });
      const markCell = el("td", {}, mark(d));
      const tr = el("tr", {},
        el("td", { className: "old" }, p.old),
        el("td", { className: "new" }, input, el("div", { className: "why" }, p.reason || "")),
        el("td", {}, p.area),
        el("td", { className: "muted" }, p.date_source === "content" ? "text" : "file date"),
        el("td", {}, el("meter", { className: "conf", min: 0, max: 1, value: p.confidence, title: `${Math.round(p.confidence * 100)} %` })),
        markCell,
        el("td", {}, el("div", { className: "row-actions" },
          button("✓", "Approve (F1)", () => decide(p, "approve")),
          button("✕", "Reject (F2)", () => decide(p, "reject")))),
      );
      tr.addEventListener("click", (e) => { if (e.target.tagName !== "INPUT") { selected = i; highlight(); } });
      tr.dataset.id = p.id;
      tr.setAttribute("aria-selected", String(i === selected));
      return tr;
    }));
    summary();
  }

  function button(text, title, fn) {
    const b = el("button", { className: "ghost", textContent: text, title, type: "button" });
    b.addEventListener("click", (e) => { e.stopPropagation(); fn(); });
    return b;
  }

  function mark(d) {
    const span = el("span", { className: "mark", textContent: d ? label[d.choice] : "" });
    span.dataset.v = d?.choice || "";
    return span;
  }

  function highlight() {
    [...rowsEl.children].forEach((tr, i) => tr.setAttribute("aria-selected", String(i === selected)));
    rowsEl.children[selected]?.scrollIntoView({ block: "nearest" });
  }

  function decide(p, choice) {
    if (choice === "approve") {
      const typed = rowsEl.querySelector(`tr[data-id="${p.id}"] input`)?.value.trim();
      decisions.set(p.id, typed && typed !== p.new ? { choice: "edit", name: typed } : { choice: "approve" });
    } else decisions.set(p.id, { choice });
    const tr = rowsEl.querySelector(`tr[data-id="${p.id}"]`);
    tr?.children[5].replaceChildren(mark(decisions.get(p.id)));
    summary();
  }

  function summary() {
    const n = { approve: 0, edit: 0, reject: 0 };
    decisions.forEach((d) => { n[d.choice] += 1; });
    const open = proposals.length - decisions.size;
    $("summary").textContent = proposals.length
      ? `${proposals.length} proposals · ${n.approve + n.edit} to rename · ${n.reject} to keep · ${open} undecided`
      : "No proposals. Pick a folder and scan it.";
    $("apply").disabled = decisions.size === 0;
  }

  async function load() {
    const { proposals: list } = await api("/api/rename/proposals?status=pending");
    proposals = list.sort((a, b) => a.confidence - b.confidence);
    [...decisions.keys()].forEach((id) => { if (!proposals.some((p) => p.id === id)) decisions.delete(id); });
    const areas = [...new Set(proposals.map((p) => p.area))].sort();
    const current = $("area").value;
    $("area").replaceChildren(el("option", { value: "", textContent: "all" }),
      ...areas.map((a) => el("option", { value: a, textContent: a })));
    $("area").value = areas.includes(current) ? current : "";
    render();
  }

  async function loadRoots() {
    const { roots } = await api("/api/rename/roots");
    $("root").replaceChildren(...roots.map((r) => el("option", { value: r.name, textContent: r.exists ? r.name : `${r.name} (missing)` })));
    $("no-roots").hidden = roots.length > 0;
    $("scan").disabled = roots.length === 0;
  }

  async function poll() {
    const job = await api("/api/rename/scan");
    const s = $("scan-state");
    if (job.state === "running") {
      s.textContent = `Reading ${job.root}…`;
      $("scan").disabled = true;
      setTimeout(poll, 2000);
      return;
    }
    $("scan").disabled = false;
    if (job.state === "done") {
      const skipped = job.result.skipped.length;
      s.textContent = `${job.result.proposed} new proposals${skipped ? `, ${skipped} files skipped (unsupported or unreadable)` : ""}.`;
      await load();
    } else if (job.state === "failed") s.textContent = `Scan failed: ${job.error}`;
  }

  $("scan").addEventListener("click", async () => {
    try { await api("/api/rename/scan", { root: $("root").value }); poll(); }
    catch (e) { $("scan-state").textContent = e.message; }
  });

  $("area").addEventListener("change", () => { selected = 0; render(); });

  $("all90").addEventListener("click", () => {
    visible().filter((p) => p.confidence >= 0.9 && !decisions.has(p.id)).forEach((p) => decisions.set(p.id, { choice: "approve" }));
    render();
  });

  $("apply").addEventListener("click", async () => {
    const items = [...decisions].map(([id, d]) => ({ id, ...d }));
    $("apply").disabled = true;
    try {
      const out = await api("/api/rename/decisions", { items });
      lastBatch = out.renamed ? out.batch_id : lastBatch;
      $("undo").hidden = !lastBatch;
      decisions.clear();
      await load();
      const why = out.skipped.length ? ` Skipped ${out.skipped.length}: ${[...new Set(out.skipped.map((s) => s.why))].join("; ")}.` : "";
      $("summary").textContent = `Renamed ${out.renamed} files.${why} ` + $("summary").textContent;
    } catch (e) { $("summary").textContent = `Nothing was changed: ${e.message}`; summary(); }
  });

  $("undo").addEventListener("click", async () => {
    if (!lastBatch) return;
    const out = await api("/api/rename/undo", { batch_id: lastBatch });
    lastBatch = null;
    $("undo").hidden = true;
    await load();
    $("summary").textContent = `Put ${out.restored} names back.${out.left.length ? ` ${out.left.length} had moved on and were left alone.` : ""} ` + $("summary").textContent;
  });

  document.addEventListener("keydown", (e) => {
    const list = visible();
    const p = list[selected];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (document.activeElement?.tagName === "INPUT" && !e.altKey) document.activeElement.blur();
      selected = Math.max(0, Math.min(list.length - 1, selected + (e.key === "ArrowDown" ? 1 : -1)));
      highlight();
      e.preventDefault();
    } else if (p && (e.key === "F1" || e.key === "F2")) {
      e.preventDefault();
      decide(p, e.key === "F1" ? "approve" : "reject");
      selected = Math.min(list.length - 1, selected + 1);
      highlight();
    } else if (p && e.key === "F3") {
      e.preventDefault();
      const input = rowsEl.children[selected]?.querySelector("input");
      input?.focus();
      input?.select();
    } else if (e.key === "Enter" && document.activeElement?.tagName === "INPUT" && p) {
      decide(p, "approve");
      document.activeElement.blur();
    }
  });

  loadRoots().then(load).then(poll).catch((e) => { $("summary").textContent = e.message; });
})();
