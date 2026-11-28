const byId = (id) => document.getElementById(id);
const active = new Set(["queued", "running"]);

function node(tag, text = "", className = "") {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(text, action) {
  const control = node("button", text, "button");
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

function renderEvents(events) {
  const list = node("ol", "", "research-events");
  for (const event of events) {
    const item = node("li");
    item.append(node("strong", event.role), node("p", event.detail));
    const values = [
      event.data.strategy && "Retrieval: " + event.data.strategy,
      event.data.model && "Model: " + event.data.model,
      event.data.passages != null && "Passages: " + event.data.passages,
      event.data.prompt_tokens != null && "Input tokens: " + event.data.prompt_tokens,
      event.data.output_tokens != null && "Output tokens: " + event.data.output_tokens,
      event.data.latency_ms != null && "Latency: " + event.data.latency_ms + " ms",
    ].filter(Boolean);
    if (values.length) item.append(node("p", values.join(" · "), "format-help"));
    if (event.data.queries?.length) {
      const queries = node("ul");
      for (const query of event.data.queries) queries.append(node("li", query));
      item.append(queries);
    }
    list.append(item);
  }
  return list;
}

function exportReport(run) {
  const lines = ["# " + run.question, "", "**Run** " + run.id, "", "## Findings", ""];
  for (const finding of run.report.findings) lines.push("- " + finding.text + " [" + finding.ref + "]");
  if (!run.report.findings.length) lines.push("No verified findings.");
  lines.push("", "## Potential disagreements", "");
  for (const disagreement of run.report.disagreements) {
    lines.push("- " + disagreement.values.join(" versus ") + " [" + disagreement.refs.join(", ") + "]");
  }
  if (!run.report.disagreements.length) lines.push("No matching statements with different values were flagged.");
  lines.push("", "## Evidence", "");
  for (const item of run.evidence) {
    lines.push("### " + item.ref + " · " + item.name, "", item.location + " · Version " + item.version, "",
      ...item.quote.split("\n").map((line) => "> " + line), "");
  }
  const href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/markdown" }));
  const link = node("a");
  link.href = href;
  link.download = "nexus-research-" + run.id.slice(0, 10) + ".md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

export function createResearchWorkspace(api) {
  let workspace = "";
  let view = "";
  let selection = "";
  let request;
  let timer;
  let signature = "";
  const deleting = new Set();
  const form = byId("research-form");
  const model = byId("research-model");
  const runStatus = byId("research-run-status");

  function resource(id = "") {
    return "/workspaces/" + encodeURIComponent(workspace) + "/research" + id;
  }

  function showError(element, message) {
    element.replaceChildren(node("p", message, "status error"));
  }

  function renderRun(run, target) {
    const heading = node("h2", run.question);
    const state = node("p", run.cancel_requested && active.has(run.status) ? "Cancelling…" : run.status, "research-state");
    const actions = node("div", "", "research-actions");
    if (active.has(run.status) && !run.cancel_requested) {
      const cancel = button("Cancel run", async () => {
        cancel.disabled = true;
        try {
          await api(resource("/" + run.id + "/cancel"), { method: "POST" });
          void update();
        } catch (error) {
          target.append(node("p", error.message, "status error"));
          cancel.disabled = false;
        }
      });
      actions.append(cancel);
    }
    if (view === "agent-monitor") {
      const link = node("a", "Open research report", "button");
      link.href = "/#deep-research";
      actions.append(link);
    } else if (run.report) {
      actions.append(button("Download report", () => exportReport(run)));
    }
    target.replaceChildren(heading, state, actions);
    if (run.failure) target.append(node("p", run.failure, "status error"));

    if (view === "agent-monitor" || !run.report) {
      if (run.events.length) target.append(renderEvents(run.events));
      else if (run.status === "queued") target.append(node("p", "Waiting for the research worker.", "status"));
      return;
    }

    const evidence = new Map();
    const excerpts = node("div", "", "research-excerpts");
    for (const passage of run.evidence) {
      const block = node("details", "", "research-passage");
      block.append(node("summary", passage.ref + " · " + passage.name + " · " + passage.location),
        node("blockquote", passage.quote));
      const full = node("details", "", "research-full");
      full.append(node("summary", "Read full passage"), node("p", passage.body));
      const original = node("a", "Download version " + passage.version, "text-action");
      original.href = "/api/workspaces/" + encodeURIComponent(workspace) + "/sources/"
        + encodeURIComponent(passage.source_id) + "/versions/" + passage.version;
      block.append(full, original);
      evidence.set(passage.ref, block);
      excerpts.append(block);
    }
    function reference(ref) {
      const control = button(ref, () => {
        const block = evidence.get(ref);
        if (!block) return;
        block.open = true;
        block.querySelector("summary").focus();
      });
      control.className = "citation-link";
      control.setAttribute("aria-label", "Open citation " + ref);
      return control;
    }
    const findings = node("ul");
    for (const claim of run.report.findings) {
      const item = node("li", claim.text);
      item.append(reference(claim.ref));
      findings.append(item);
    }
    target.append(node("h3", "Verified findings"), findings.children.length ? findings :
      node("p", "The run produced no verified findings. Review the supporting excerpts below."));
    const conflicts = node("ul");
    for (const disagreement of run.report.disagreements) {
      const item = node("li", "Different values in matching statements: " + disagreement.values.join(" and "));
      item.append(...disagreement.refs.map(reference));
      conflicts.append(item);
    }
    target.append(node("h3", "Potential disagreements"), conflicts.children.length ? conflicts :
      node("p", "No matching statements with differing values were flagged."));
    target.append(node("h3", "Supporting passages"), excerpts.children.length ? excerpts :
      node("p", "No supporting passages are available."));
    const trace = node("details", "", "context-details");
    trace.append(node("summary", "Research plan and execution"), renderEvents(run.events));
    target.append(trace);
  }

  async function deleteRun(run, control) {
    if (deleting.has(run.id) || !window.confirm(`Delete “${run.question}” and its report and execution history?`)) {
      return;
    }
    const owner = workspace;
    const restoreFocus = document.activeElement === control;
    deleting.add(run.id);
    control.disabled = true;
    runStatus.textContent = "";
    runStatus.classList.remove("error");
    try {
      await api(resource("/" + run.id), { method: "DELETE" });
    } catch (error) {
      if (workspace === owner) {
        runStatus.textContent = error.message;
        runStatus.classList.add("error");
        byId("research-runs").querySelector(`[data-delete-run="${run.id}"]`)?.removeAttribute("disabled");
      }
      return;
    } finally {
      deleting.delete(run.id);
    }
    if (workspace !== owner) return;
    runStatus.textContent = "Research run deleted.";
    await update();
    if (restoreFocus && workspace === owner && view === "deep-research" && document.activeElement === document.body) {
      (byId("research-runs").querySelector('[aria-current="true"]') || byId("research-question")).focus();
    }
  }

  function renderList(runs, parent) {
    const current = [...parent.querySelectorAll(".research-run")].map((control) => control.dataset.signature).join("|");
    const next = runs.map((run) => [run.id, run.status, selection === run.id].join(":")).join("|");
    if (current === next && parent.childElementCount) return;
    parent.replaceChildren();
    if (!runs.length) parent.append(node("p", "No research runs yet.", "status"));
    for (const run of runs) {
      const control = button(run.question, () => {
        selection = run.id;
        void update();
      });
      control.className = "research-run";
      control.dataset.signature = [run.id, run.status, selection === run.id].join(":");
      if (run.id === selection) control.setAttribute("aria-current", "true");
      control.append(node("span", run.status, "research-kind"));
      const row = node("div", "", "research-run-row");
      row.append(control);
      if (view === "deep-research" && !active.has(run.status)) {
        const remove = button("Delete", () => void deleteRun(run, remove));
        remove.className = "button button-quiet research-delete";
        remove.dataset.deleteRun = run.id;
        remove.setAttribute("aria-label", "Delete research run: " + run.question);
        remove.disabled = deleting.has(run.id);
        row.append(remove);
      }
      parent.append(row);
    }
  }

  async function update() {
    request?.abort();
    clearTimeout(timer);
    const interval = new AbortController();
    request = interval;
    if (!workspace || !["deep-research", "agent-monitor"].includes(view)) return;
    const monitor = view === "agent-monitor";
    const list = byId(monitor ? "monitor-runs" : "research-runs");
    const target = byId(monitor ? "monitor-run" : "research-report");
    try {
      const runs = await api(resource(), { signal: interval.signal });
      if (interval.signal.aborted) return;
      if (!runs.some((run) => run.id === selection)) selection = runs[0]?.id || "";
      renderList(runs, list);
      if (selection) {
        const run = await api(resource("/" + selection), { signal: interval.signal });
        if (interval.signal.aborted) return;
        const next = JSON.stringify([view, run]);
        if (signature !== next) {
          renderRun(run, target);
          signature = next;
        }
      } else {
        signature = "";
        target.replaceChildren(node("p", "Start a research run to see its evidence and progress.", "status"));
      }
      if (runs.some((run) => active.has(run.status))) timer = setTimeout(() => void update(), 900);
    } catch (error) {
      if (!interval.signal.aborted) {
        signature = "";
        showError(target, error.message);
      }
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!workspace) return;
    const owner = workspace;
    const submit = byId("start-research");
    const status = byId("research-form-status");
    submit.disabled = true;
    status.textContent = "Queuing research…";
    try {
      const question = byId("research-question").value.trim();
      const result = await api(resource(), { method: "POST", data: {
        question, model: model.value, mode: byId("research-mode").value, strategy: byId("research-strategy").value,
      } });
      if (owner !== workspace) return;
      selection = result.id;
      status.textContent = "";
      void update();
    } catch (error) {
      if (owner === workspace) status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  model.addEventListener("change", () => {
    byId("research-model-note").hidden = model.value === "local";
  });
  return {
    open(id, section) {
      if (id !== workspace) {
        workspace = id;
        selection = "";
        byId("research-question").value = "";
        byId("research-form-status").textContent = "";
        runStatus.textContent = "";
        runStatus.classList.remove("error");
        for (const element of ["research-runs", "monitor-runs", "research-report", "monitor-run"]) byId(element).replaceChildren();
      }
      view = section;
      signature = "";
      void update();
    },
    models(values) {
      model.replaceChildren(...Object.entries(values).map(([id, item]) =>
        new Option(item.label, id, id === "local", id === "local")));
    },
    strategies(values) {
      const selected = values.adaptive ? "adaptive" : "bm25";
      byId("research-strategy").replaceChildren(...Object.entries(values).map(([id, label]) =>
        new Option(label, id, selected === id, selected === id)));
    },
  };
}
