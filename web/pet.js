(() => {
  "use strict";

  const byId = (id) => document.getElementById(`pet-${id}`);
  const mascot = byId("mascot");
  const status = byId("status");
  const connection = byId("connection");
  const form = byId("form");
  const input = byId("input");
  const submit = byId("submit");
  const recovery = byId("recovery");
  const retryButton = byId("retry");
  const retryModel = byId("retry-model");
  const resultCard = byId("result");
  const resultTitle = byId("result-title");
  const answer = byId("answer");
  const deviceLine = byId("device");
  const route = byId("route");
  const steps = byId("steps");
  const trace = steps.closest("details");
  const files = byId("files");
  const approval = byId("approval");
  const routing = byId("routing");
  const examples = document.querySelectorAll(".pet-example[data-prompt]");
  const artifactFolders = new Set(["out", "outbox", "notes", "docs"]);
  const devices = new Set(["CPU", "GPU", "NPU"]);

  let busy = false;
  let healthCheck = 0;
  let pendingRetry = null;

  function setState(state, message) {
    mascot.dataset.state = state;
    status.textContent = message;
  }

  function setBusy(value) {
    busy = value;
    form.setAttribute("aria-busy", String(value));
    input.readOnly = value;
    submit.disabled = value;
    examples.forEach((example) => { example.disabled = value; });
  }

  async function getJSON(path, options) {
    const response = await fetch(path, { ...options, mode: "same-origin", redirect: "error" });
    if (!response.ok) {
      const error = new Error(`Request failed (${response.status})`);
      error.status = response.status;
      error.body = await response.json().catch(() => null);
      throw error;
    }
    return response.json();
  }

  function clearRetry() {
    pendingRetry = null;
    recovery.hidden = true;
  }

  async function checkConnection() {
    const check = ++healthCheck;
    let message = "Couldn’t reach the local server";
    let online = false;
    try {
      const health = await getJSON("/api/health");
      online = health.lemonade === true;
      message = online ? "Lemonade is reachable" : "Lemonade is unavailable";
    } catch {
      // The form can retry independently of this status check.
    }
    if (check !== healthCheck) return;
    connection.dataset.state = online ? "online" : "offline";
    connection.textContent = message;
  }

  function updateList(element, items) {
    element.replaceChildren(...items.map((content) => {
      const item = document.createElement("li");
      item.append(content);
      return item;
    }));
    element.hidden = items.length === 0;
  }

  function fileLink(file) {
    if (typeof file?.path !== "string") return null;
    const parts = file.path.split("/");
    // The sandbox change list also includes Hand Picked's internal storage.
    if (parts.length < 2 || !artifactFolders.has(parts[0])) return null;
    if (parts.some((part) => !part || part.startsWith("."))) return null;
    if (/[\\\u0000-\u001f\u007f\ud800-\udfff]/u.test(file.path)) return null;
    const link = document.createElement("a");
    link.href = `/api/apps/homebase/files/${parts.map(encodeURIComponent).join("/")}`;
    link.textContent = file.path;
    return link;
  }

  function renderResult(result, request) {
    const { data = {}, model, text, device } = result;
    const body = typeof text === "string" ? text.trim() : "";
    const groups = Array.isArray(data.groups) ? data.groups.filter((group) => typeof group === "string" && group) : [];
    const hasApproval = Array.isArray(data.approvals) && data.approvals.length > 0;
    const toolNames = (Array.isArray(data.steps) ? data.steps : [])
      .map((step) => step?.tool)
      .filter((tool) => typeof tool === "string" && tool && tool !== "route");
    const changedFiles = Array.isArray(data.files) ? data.files : [];

    answer.textContent = body || (hasApproval ? "There’s an approval waiting in Hand Picked." : "No answer came back.");
    deviceLine.textContent = devices.has(device) ? `Ran on ${device}` : "Device unconfirmed";
    route.textContent = [
      typeof model === "string" ? model : "",
      groups.join(", "),
    ].filter(Boolean).join(" · ");
    route.hidden = !route.textContent;
    updateList(steps, toolNames);
    if (trace) trace.hidden = toolNames.length === 0;
    updateList(files, changedFiles.map(fileLink).filter(Boolean));
    approval.hidden = !hasApproval;
    routing.onclick = () => {
      try {
        sessionStorage.setItem("miso.routing", JSON.stringify({
          prompt: request, model, device, groups, answer: body, needsApproval: hasApproval,
          backend: data.backend, steps: toolNames.map((tool) => ({ tool })),
        }));
      } catch {
        // The routing page still opens when session storage is disabled.
      }
    };
    resultCard.hidden = false;

    if (hasApproval) {
      setState("approval", "This needs your approval in Hand Picked.");
    } else if (data.max_steps_reached) {
      setState("error", "I ran out of steps. Try a more specific request.");
    } else if (body) {
      setState("ready", "Here’s what I found.");
    } else {
      setState("error", "I didn’t get an answer. You can try again.");
    }
  }

  async function runTask(request, retry) {
    const trigger = retry ? retryButton : submit;
    clearRetry();
    setBusy(true);
    resultCard.hidden = true;
    setState("working", retry ? `Retrying on ${retry.device}…` : "I’m working on that locally.");
    try {
      const result = await getJSON("/api/miso/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: request, ...(retry && { retry }) }),
      });
      renderResult(result, request);
    } catch (error) {
      const target = error.body?.retry;
      if (!retry && devices.has(target?.device) && typeof target.model === "string" && target.model) {
        pendingRetry = { request, target };
        retryButton.textContent = `Retry on ${target.device}`;
        retryModel.textContent = `Use ${target.model} for this request.`;
        recovery.hidden = false;
        setState("error", "The selected model couldn’t start for this request.");
      } else if (retry && error.status === 409) {
        setState("error", "The retry model is no longer ready on that device.");
      } else {
        setState("error", "I couldn’t finish that request.");
      }
      void checkConnection();
    } finally {
      setBusy(false);
      if (document.activeElement === document.body || document.activeElement === trigger) {
        if (pendingRetry) retryButton.focus();
        else if (retry) (resultCard.hidden ? submit : resultTitle).focus();
      }
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (busy) return;
    const request = input.value.trim();
    if (!request) {
      status.textContent = "Type a request or choose an example.";
      input.focus();
      return;
    }
    void runTask(request, null);
  });

  retryButton.addEventListener("click", () => {
    if (!busy && pendingRetry && input.value.trim() === pendingRetry.request) {
      void runTask(pendingRetry.request, pendingRetry.target);
    }
  });

  input.addEventListener("input", clearRetry);
  examples.forEach((example) => {
    example.addEventListener("click", () => {
      if (busy) return;
      clearRetry();
      input.value = example.dataset.prompt;
      input.focus();
    });
  });

  void checkConnection();
})();
