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
let candidates = [];
function updateControls() {
  element("run").disabled = comparing || loadingModels || !candidates.length;
  element("refresh").disabled = comparing || loadingModels;
  element("replay").disabled = comparing;
  element("demo").disabled = comparing;
  element("dataset").disabled = comparing || loadingModels;
}

async function refreshModels() {
  loadingModels = true;
  updateControls();
  try {
    const data = await load("/api/handpicked/options");
    candidates = data.candidates || [];
    element("dataset").replaceChildren(new Option("Public demo decisions (fictional)", "public"));
    if (data.private) {
      element("dataset").add(new Option("Your past decisions", "private"));
      element("dataset").value = "private";
    }
    element("availability").textContent = whyCandidates(data);
  } catch (error) {
    candidates = [];
    element("availability").textContent = error.message + " You can still replay a recorded comparison.";
  } finally {
    loadingModels = false;
    updateControls();
  }
}

const gb = value => Number.isFinite(value) ? value.toFixed(1) + " GB" : "unknown size";

// Say why these models are tested, so the choice is never a black box.
function whyCandidates(data) {
  if (!candidates.length) return "No local model fits this computer yet. Run the setup script, or replay a recorded comparison.";
  const size = Object.fromEntries(data.models.map(model => [model.id, model.size_gb]));
  const tested = candidates.map(id => id + " (" + gb(size[id]) + ")").join(", ");
  const tooBig = data.ram_limit_gb ? data.models.filter(model => model.size_gb > data.ram_limit_gb).map(model => model.id) : [];
  const unknown = data.models.filter(model => !Number.isFinite(model.size_gb)).map(model => model.id);
  const skipped = data.models.length - candidates.length - tooBig.length - unknown.length;
  const parts = ["Hand Picked will test " + tested + "."];
  parts.push(data.ram_gb
    ? "Why: this computer has " + gb(data.ram_gb) + " of RAM, and a model may use at most 70% of it (" + gb(data.ram_limit_gb) + "), the AMD GAIA rule."
    : "Why: the RAM of this computer is unknown, so every downloaded model with a known size counts.");
  if (tooBig.length) parts.push("Too big for this computer: " + tooBig.join(", ") + ".");
  if (unknown.length) parts.push("Size unknown, not tested: " + unknown.join(", ") + ".");
  if (skipped > 0) parts.push("At most 3 models are tested, spread from the smallest to the largest. " + skipped + " other model(s) wait.");
  return parts.join(" ");
}

// Say why the verdict picked this model: the scores, the 5-point rule and the size.
function whyVerdict(data) {
  const v = data.verdict, models = data.models;
  if (!models.length) return "";
  const pct = value => (100 * value).toFixed(1) + "%";
  const best = Math.max(...models.map(model => model.harness.both));
  if (v.kind === "cloud") return "Why: the best local score is " + pct(best) + ". The cloud reference is " + pct(data.cloud.both) + ". That is more than 5 points apart.";
  if (v.kind !== "local") return "Why: some model sizes are unknown, so Hand Picked cannot say which good model is the smallest.";
  const bar = Math.max(best, data.cloud ? data.cloud.both : best) - 0.05;
  const lines = models.map(model => model.model + ": " + pct(model.harness.both) + " with the harness, " + gb(model.ram_gb)
    + (model.harness.both + 1e-12 >= bar ? ", good enough" : ", below the bar"));
  let why = "Why: good enough means at most 5 points below the best local score (" + pct(best) + ")"
    + (data.cloud ? " and at most 5 points below the cloud (" + pct(data.cloud.both) + ")" : "") + ". The bar is " + pct(bar) + ". "
    + lines.join("; ") + ". Of the good-enough models, " + v.model + " is the smallest.";
  if (Number.isFinite(v.ram_saved_gb) && v.ram_saved_gb > 0) why += " It saves " + gb(v.ram_saved_gb) + " against the largest model tested.";
  return why;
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

function add(parent, tag, text) {
  const child = document.createElement(tag);
  if (text) child.textContent = text;
  parent.append(child);
  return child;
}

function showRace(data, replay) {
  const grid = element("race-models");
  grid.replaceChildren();
  const models = data.models;
  element("race").hidden = data.dataset?.kind !== "public" || !models.length || !models.every(model => {
    const matches = model.harness.exact_matches;
    return Array.isArray(matches) && matches.length === data.rows && matches.every(value => typeof value === "boolean");
  });
  if (element("race").hidden) return;
  const animate = replay && typeof Element.prototype.animate === "function" && !matchMedia("(prefers-reduced-motion: reduce)").matches;
  for (const model of models) {
    const lane = add(grid, "article");
    add(lane, "h3", model.model);
    if (model.model === data.verdict.model) {
      lane.dataset.picked = "";
      add(lane, "span", "Picked").className = "badge";
    }
    if (model.harness.device) add(lane, "span", model.harness.device).className = "badge";
    const matches = model.harness.exact_matches;
    const total = matches.filter(Boolean).length;
    const score = add(lane, "p");
    add(score, "span", total + " of " + matches.length + " matched").className = "race-score-label";
    const counter = add(score, "strong", (animate ? 0 : total) + "/" + matches.length + " matched");
    counter.setAttribute("aria-hidden", "true");
    const lanes = add(lane, "div");
    lanes.className = "race-lanes";
    const columns = ["Matched", "Missed"].map(label => {
      const column = add(lanes, "div");
      add(column, "strong", label);
      return add(column, "ul");
    });
    columns[0].dataset.match = "";
    let correct = 0;
    matches.forEach((match, index) => {
      const card = add(columns[match ? 0 : 1], "li", String(index + 1));
      card.setAttribute("aria-label", "Decision " + (index + 1));
      if (!animate) return;
      const delay = 85 * index;
      card.animate([{transform: "translateY(-.45rem)", opacity: 0}, {transform: "none", opacity: 1}],
        {duration: 210, delay, easing: "ease-out", fill: "backwards"});
      setTimeout(() => {
        if (!counter.isConnected) return;
        if (match) correct += 1;
        counter.textContent = correct + "/" + matches.length + " matched";
      }, delay + 210);
    });
  }
}

function showReference(data) {
  const {models, verdict, cloud} = data;
  const reference = element("cloud-reference");
  reference.hidden = !Number.isFinite(cloud?.both);
  if (!reference.hidden) {
    reference.textContent = "Cloud reference · " + percent(cloud.both) + " matched"
      + (cloud.measured ? " · measured " + cloud.measured : "");
  }
  const picked = models.find(model => model.model === verdict.model);
  const largest = Math.max(...models.map(model => model.ram_gb));
  const savings = element("size-savings");
  savings.hidden = verdict.kind !== "local" || !Number.isFinite(verdict.ram_saved_gb) || !Number.isFinite(largest)
    || !Number.isFinite(picked?.ram_gb);
  if (!savings.hidden) {
    element("size-label").textContent = gb(picked.ram_gb) + " picked vs " + gb(largest)
      + " largest · " + (verdict.ram_saved_gb > 0 ? gb(verdict.ram_saved_gb) + " less estimated model memory" : "no model memory savings");
    element("size-meter").max = largest;
    element("size-meter").value = picked.ram_gb;
  }
}

async function compare(replay, bundled = false) {
  comparing = true;
  updateControls();
  element("verdict").textContent = "";
  element("why").textContent = "";
  element("race").hidden = true;
  element("race-models").replaceChildren();
  element("cloud-reference").hidden = true;
  element("size-savings").hidden = true;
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
    const data = replay ? await load("/api/handpicked/replay" + (bundled ? "?bundled=true" : "")) : await load("/api/handpicked/run", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({dataset: element("dataset").value})
    });
    showRows(data.models);
    showRace(data, replay);
    showReference(data);
    const origin = data.bundled ? "Bundled recorded comparison" : replay ? "Saved comparison" : "Comparison complete";
    element("status").textContent = [origin, data.dataset?.label, data.rows + " items"].filter(Boolean).join(" · ");
    const v = data.verdict;
    let verdict = "Insufficient evidence to recommend a model.";
    if (v.kind === "local") verdict = "Use " + v.model + ". It is the smallest model here that sorts as well as the best one.";
    if (v.kind === "local" && !data.cloud) verdict += " (local comparison only).";
    if (v.kind === "cloud") verdict = "Cloud is better here by " + (100 * v.gap).toFixed(1) + " points. No local model is good enough yet.";
    element("verdict").textContent = verdict;
    element("why").textContent = whyVerdict(data);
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
element("demo").onclick = () => compare(true, true);
element("refresh").onclick = refreshModels;
refreshModels();
load("/api/hardware").then(hw => {
  const npu = hw.devices?.find(device => device.kind === "amd_npu");
  element("hardware").textContent = [hw.processor || "Processor unknown", "RAM: " + (hw.memory || "unknown"),
    "AMD NPU: " + (npu ? (npu.available ? "available" : "unavailable") : "unknown")].join(" · ");
}).catch(() => { element("hardware").textContent = "Hardware details unavailable."; });
