"use strict";
const element = id => document.getElementById(id);
const percent = score => Number.isFinite(score) ? (100 * score).toFixed(1) + "%" : "Unknown";

async function load(path, options = {}) {
  const response = await fetch(path, {cache: "no-store", ...options});
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || data.error || "Request failed. Please retry.");
  return data;
}

let comparing = false;
let loadingModels = false;
function updateControls() {
  const distinct = element("first").value && element("second").value && element("first").value !== element("second").value;
  element("run").disabled = comparing || loadingModels || !distinct;
  element("refresh").disabled = comparing || loadingModels;
  element("replay").disabled = comparing;
  for (const id of ["dataset", "first", "second"]) element(id).disabled = comparing || loadingModels;
}

async function refreshModels() {
  loadingModels = true;
  updateControls();
  try {
    const data = await load("/api/handpicked/options");
    const ids = data.models.map(model => model.id);
    const preferred = [...new Set([...data.preferred.filter(id => ids.includes(id)), ...ids])];
    for (const [index, name] of ["first", "second"].entries()) {
      const select = element(name);
      select.replaceChildren(...ids.map(id => new Option(id, id)));
      select.value = preferred[index] || "";
    }
    element("dataset").replaceChildren(new Option("Public demo decisions", "public"));
    if (data.private) element("dataset").add(new Option("Private labelled decisions", "private"));
    element("availability").textContent = ids.length < 2
      ? "Download two direct chat models in Lemonade and refresh, or replay a recorded comparison."
      : "Choose two different downloaded models. Public demo decisions are fictional.";
  } catch (error) {
    element("first").replaceChildren();
    element("second").replaceChildren();
    element("availability").textContent = error.message + " You can still replay a recorded comparison.";
  } finally {
    loadingModels = false;
    updateControls();
  }
}

function showRows(models) {
  element("rows").replaceChildren();
  for (const model of models) {
    const row = element("rows").insertRow();
    const h = model.harness;
    const rounded = value => Number.isFinite(value) ? Number(value.toFixed(2)) : null;
    for (const value of [model.model, percent(model.raw.both), percent(h.both), rounded(h.seconds_per_item),
      rounded(h.tokens_per_s), h.device, model.model_size_gb ?? model.ram_gb, h.schema]) {
      row.insertCell().textContent = value ?? "Unknown";
    }
  }
  element("results").hidden = !models.length;
}

async function compare(replay) {
  comparing = true;
  updateControls();
  element("verdict").textContent = "";
  element("status").textContent = replay ? "Reading the saved run…" : "Scoring the local models…";
  showRows([]);
  let active = true;
  async function poll() {
    if (!active) return;
    try {
      const state = await load("/api/handpicked/status");
      if (active && state.running) showRows(state.models);
    } catch { /* The run request reports connection failures. */ }
    if (active) setTimeout(poll, 800);
  }
  if (!replay) setTimeout(poll, 800);
  try {
    const data = replay ? await load("/api/handpicked/replay") : await load("/api/handpicked/run", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({models: [element("first").value, element("second").value], dataset: element("dataset").value})
    });
    showRows(data.models);
    const origin = data.bundled ? "Bundled recorded comparison" : replay ? "Saved comparison" : "Comparison complete";
    element("status").textContent = [origin, data.dataset?.label, data.rows + " items"].filter(Boolean).join(" · ");
    const v = data.verdict;
    let verdict = "Insufficient evidence to recommend a model.";
    if (v.kind === "local") verdict = "Recommended local model: " + v.model;
    if (v.kind === "local" && !data.cloud) verdict += " (local comparison only).";
    if (v.kind === "cloud") verdict = "The cloud reference scored " + (100 * v.gap).toFixed(1) + " percentage points higher.";
    element("verdict").textContent = verdict;
  } catch (error) {
    element("status").textContent = error.message;
  } finally {
    active = false;
    comparing = false;
    updateControls();
  }
}
element("run").onclick = () => compare(false);
element("replay").onclick = () => compare(true);
element("refresh").onclick = refreshModels;
element("first").onchange = element("second").onchange = updateControls;
refreshModels();
load("/api/hardware").then(hw => {
  const npu = hw.devices?.find(device => device.kind === "amd_npu");
  element("hardware").textContent = [hw.processor || "Processor unknown", "RAM: " + (hw.memory || "unknown"),
    "AMD NPU: " + (npu ? (npu.available ? "available" : "unavailable") : "unknown")].join(" · ");
}).catch(() => { element("hardware").textContent = "Hardware details unavailable."; });
