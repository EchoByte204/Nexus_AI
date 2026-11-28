const byId = (id) => document.getElementById(id);
const active = new Set(["queued", "running"]);

function node(tag, text = "", className = "") {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

export function createUploadHistory(api, reloadSources) {
  const panel = byId("ingestion-history");
  const list = byId("ingestion-list");
  const status = byId("ingestion-status");
  let workspace = "";
  let view = "";
  let request;
  let timer;
  let wasActive = false;
  let signature = "";

  const base = (id) => "/workspaces/" + encodeURIComponent(id) + "/ingestion";

  function render(jobs) {
    const next = JSON.stringify(jobs);
    if (next === signature) return;
    signature = next;
    list.replaceChildren();
    if (!jobs.length) list.append(node("p", "No uploads recorded yet.", "status"));
    for (const job of jobs) {
      const row = node("article", "", "ingestion-row");
      row.append(node("strong", job.name), node("span",
        job.cancel_requested && active.has(job.status) ? "Cancelling…" : job.status, "research-state"));
      if (job.error) row.append(node("p", job.error, "status error"));
      const actions = active.has(job.status) ? (job.cancel_requested ? [] : ["cancel"]) : [
        ...(job.retryable ? ["retry"] : []), "dismiss",
      ];
      const controls = node("div", "", "research-actions");
      for (const action of actions) {
        const button = node("button", action[0].toUpperCase() + action.slice(1), "button button-quiet");
        button.type = "button";
        button.setAttribute("aria-label", button.textContent + " " + job.name);
        button.addEventListener("click", async () => {
          const owner = workspace;
          button.disabled = true;
          try {
            await api(base(owner) + "/" + job.id + "/" + action, { method: "POST" });
            if (owner === workspace) {
              if (action === "retry") wasActive = true;
              void refresh();
            }
          } catch (error) {
            if (owner === workspace) status.textContent = error.message;
            button.disabled = false;
          }
        });
        controls.append(button);
      }
      row.append(controls);
      list.append(row);
    }
  }

  async function refresh() {
    clearTimeout(timer);
    request?.abort();
    if (!workspace || view !== "knowledge-base") return;
    const controller = new AbortController();
    request = controller;
    try {
      const jobs = await api(base(workspace), { signal: controller.signal });
      if (controller.signal.aborted) return;
      status.textContent = "";
      render(jobs);
      const busy = jobs.some((job) => active.has(job.status));
      if (wasActive && !busy) await reloadSources(workspace);
      if (controller.signal.aborted) return;
      wasActive = busy;
      if (busy) timer = setTimeout(() => void refresh(), 850);
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = error.message;
    }
  }

  return {
    open(id, section) {
      if (id !== workspace) {
        workspace = id;
        wasActive = false;
        signature = "";
        list.replaceChildren();
      }
      view = section;
      void refresh();
    },
    async upload(id, file, visual, progress) {
      const queued = await api(base(id) + (visual ? "?vision=true" : ""), {
        method: "POST", headers: {
          "X-File-Name": encodeURIComponent(file.name), "Content-Type": "application/octet-stream",
        }, body: file,
      });
      if (id === workspace && view === "knowledge-base") {
        panel.open = true;
        void refresh();
      }
      while (true) {
        const job = await api(base(id) + "/" + queued.id);
        if (job.status === "completed") {
          if (id === workspace) void refresh();
          return job.result;
        }
        if (!active.has(job.status)) {
          if (id === workspace) void refresh();
          throw new Error(job.error || "Upload " + job.status + ".");
        }
        progress(job.name + " · " + (job.status === "queued" ? "queued" : "processing"));
        await new Promise((resolve) => setTimeout(resolve, 380));
      }
    },
  };
}
