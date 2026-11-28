const byId = (id) => document.getElementById(id);
const number = (value) => new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 }).format(value);

function node(tag, text = "", className = "") {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function table(headers, rows, caption) {
  const wrapper = node("div", "", "analysis-table");
  const grid = node("table");
  grid.append(node("caption", caption));
  const head = node("thead");
  const cells = node("tr");
  for (const header of headers) {
    const cell = node("th", header);
    cell.scope = "col";
    cells.append(cell);
  }
  head.append(cells);
  const body = node("tbody");
  for (const row of rows) {
    const line = node("tr");
    for (const value of row) line.append(node("td", value == null ? "—" : String(value)));
    body.append(line);
  }
  grid.append(head, body);
  wrapper.append(grid);
  return wrapper;
}

function histogram(column) {
  const figure = node("figure", "", "analysis-chart");
  figure.append(node("figcaption", column.name + " distribution"));
  const bars = node("ol");
  const maximum = Math.max(...column.stats.bins);
  for (const [index, value] of column.stats.bins.entries()) {
    const row = node("li");
    const meter = node("meter");
    meter.max = maximum;
    meter.value = value;
    meter.setAttribute("aria-label", "Bin " + (index + 1) + ": " + value + " records");
    row.append(node("span", String(index + 1)), meter, node("span", String(value)));
    bars.append(row);
  }
  figure.append(bars, node("p", number(column.stats.min) + " to " + number(column.stats.max), "format-help"));
  return figure;
}

function renderProfile(data, target, allowPython) {
  const heading = node("h2", data.name);
  target.replaceChildren(heading, node("p", "Version " + data.version, "format-help"));
  if (data.kind === "code") {
    target.append(node("p", data.lines + " lines", "format-help"));
    if (data.issue) target.append(node("p", data.issue, "status error"));
    if (data.symbols.length) target.append(table(
      ["Type", "Name", "Line"], data.symbols.map((item) => [item.kind, item.label, item.line]), "Python symbols",
    ));
    target.append(node("pre", data.preview, "analysis-code"));
    if (allowPython && data.name.toLowerCase().endsWith(".py") && data.lines <= 240 && data.preview.length <= 12000) {
      const load = node("button", "Use in Python editor", "button");
      load.type = "button";
      load.addEventListener("click", () => {
        byId("python-code").value = data.preview;
        byId("python-code").focus();
      });
      target.append(load);
    }
    return;
  }
  target.append(node("p", number(data.rows) + " records · " + data.columns.length + " columns", "format-help"));
  target.append(table(["Column", "Filled", "Missing", "Numeric", "Mean", "Median", "Std. dev."],
    data.columns.map((col) => [col.name, number(col.filled), number(col.missing), number(col.numeric),
      col.stats && number(col.stats.mean), col.stats && number(col.stats.median), col.stats && number(col.stats.stddev)]),
    "Column profile"));
  const numeric = data.columns.filter((column) => column.stats);
  if (numeric.length) {
    const label = node("label", "Chart column", "label");
    label.htmlFor = "analysis-chart-column";
    const chooser = node("select");
    chooser.id = "analysis-chart-column";
    chooser.replaceChildren(...numeric.map((column, index) => new Option(column.name, String(index))));
    const chart = node("div");
    const update = () => chart.replaceChildren(histogram(numeric[Number(chooser.value)]));
    chooser.addEventListener("change", update);
    update();
    target.append(label, chooser, chart);
  }
  target.append(table(data.columns.map((column) => column.name), data.preview, "First " + data.preview.length + " records"));
}

function resultChart(result) {
  const plot = node("figure", "", "analysis-result-chart");
  plot.append(node("figcaption", result.headers[1]));
  const values = result.rows.filter((row) => typeof row[1] === "number");
  const low = Math.min(0, ...values.map((row) => row[1]));
  const high = Math.max(0, ...values.map((row) => row[1]));
  const items = node("ul");
  for (const [label, value] of values) {
    const item = node("li");
    const bar = node("meter");
    bar.min = low;
    bar.max = high > low ? high : 1;
    bar.value = value;
    bar.setAttribute("aria-label", label + " " + number(value));
    item.append(node("span", label), bar, node("strong", number(value)));
    items.append(item);
  }
  plot.append(items);
  return plot;
}

export function createAnalysisWorkspace(api) {
  let workspace = "";
  let view = "";
  let request;
  let currentType;
  let version;
  let pythonConfigured = false;
  let pythonRunning = false;
  let draftKey = "";
  const sessions = new Map();
  const pending = new Set();
  const source = byId("analysis-source");
  const status = byId("analysis-status");
  const output = byId("analysis-profile");
  const python = byId("run-python");
  const pythonCode = byId("python-code");
  const profile = byId("analysis-profile-panel");
  const chat = byId("analysis-chat-form");
  const question = byId("analysis-question");
  const messages = byId("analysis-messages");
  const ask = byId("analysis-ask");
  const draft = byId("analysis-draft");
  const model = byId("analysis-model");

  function home() {
    return "/workspaces/" + encodeURIComponent(workspace) + "/analysis";
  }

  function sessionKey() {
    return currentType === "dataset" ? [workspace, source.value, version].join("/") : "";
  }

  function syncControls() {
    const key = sessionKey();
    question.disabled = !key;
    question.placeholder = key ? "Ask about " + source.selectedOptions[0].text + "…" : "Select a dataset to ask a question…";
    ask.disabled = draft.disabled = !key || pending.has(key) || !question.value.trim();
    python.disabled = !pythonConfigured || pythonRunning || Boolean(draftKey && draftKey !== key);
    byId("analysis-chat-status").textContent = pending.has(key) ? "Analyzing your request…" : "";
  }

  function renderChat() {
    const key = sessionKey();
    if (draftKey && draftKey !== key) {
      pythonCode.value = "";
      draftKey = "";
    }
    messages.replaceChildren();
    const entries = sessions.get(key) || [];
    if (!entries.length) {
      messages.append(node("p", key
        ? "Try “What values are missing?”, “Show outliers in sales”, or “Average sales by region” using your column names."
        : "Select a CSV or JSON file to start a dataset conversation.", "analysis-chat-empty"));
    }
    for (const { text, response, error } of entries) {
      const entry = node("article", "", "analysis-turn");
      entry.append(node("h3", text));
      if (error) entry.append(node("p", error, "status error"));
      if (response?.result) {
        const result = response.result;
        entry.append(node("h4", result.title), node("p", result.detail));
        if (result.headers.length) {
          entry.append(table(result.headers, result.rows.map((row) => row.map(
            (value) => typeof value === "number" ? number(value) : value,
          )), result.title + " results"));
        }
        if (result.chart) entry.append(resultChart(result));
      }
      if (response?.draft) {
        entry.append(node("h4", "Python draft"), node("p", response.draft.method),
          node("pre", response.draft.code, "analysis-code"));
        const use = node("button", "Use in Python editor", "button");
        use.type = "button";
        use.addEventListener("click", () => {
          pythonCode.value = response.draft.code;
          draftKey = key;
          pythonCode.focus();
        });
        entry.append(use);
      }
      messages.append(entry);
    }
    messages.scrollTop = messages.scrollHeight;
    syncControls();
  }

  async function inspect(id, signal) {
    if (!id) return;
    currentType = "";
    version = undefined;
    syncControls();
    status.textContent = "Analyzing source…";
    profile.hidden = true;
    try {
      const data = await api(home() + "/" + encodeURIComponent(id), { signal });
      if (signal?.aborted || source.value !== id) return;
      currentType = data.kind;
      version = data.version;
      renderProfile(data, output, !python.disabled);
      profile.hidden = false;
      profile.open = data.kind === "code";
      status.textContent = data.kind === "dataset"
        ? number(data.rows) + " records · " + data.columns.length + " columns · Version " + data.version : "";
    } catch (error) {
      if (!signal?.aborted && source.value === id) {
        status.textContent = error.message;
        output.replaceChildren();
      }
    }
    if (!signal?.aborted && source.value === id) renderChat();
  }

  async function load() {
    request?.abort();
    if (!workspace || view !== "data-analysis") return;
    const controller = new AbortController();
    request = controller;
    source.disabled = true;
    currentType = "";
    syncControls();
    status.textContent = "Loading analysis sources…";
    try {
      const settings = await api(home(), { signal: controller.signal });
      if (controller.signal.aborted) return;
      const previous = source.value;
      source.replaceChildren(...settings.sources.map((item) => new Option(item.name, item.id)));
      if (settings.sources.some((item) => item.id === previous)) source.value = previous;
      source.disabled = !settings.sources.length;
      pythonConfigured = settings.python_configured;
      syncControls();
      byId("python-status").textContent = settings.python_configured
        ? "The selected dataset is available as rows and columns."
        : "Configure a trusted local Docker image to enable Python execution.";
      if (source.disabled) {
        status.textContent = "Add a CSV, JSON, or source code file in Knowledge Base.";
        output.replaceChildren();
        profile.hidden = true;
        renderChat();
      } else {
        await inspect(source.value, controller.signal);
      }
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = error.message;
    }
  }

  source.addEventListener("change", () => {
    question.value = "";
    byId("python-result").hidden = true;
    void inspect(source.value, request?.signal);
  });
  question.addEventListener("input", syncControls);
  question.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || ask.disabled) return;
    event.preventDefault();
    chat.requestSubmit(ask);
  });
  model.addEventListener("change", () => {
    byId("analysis-model-note").hidden = model.value !== "openai-sol";
  });
  chat.addEventListener("submit", async (event) => {
    event.preventDefault();
    const key = sessionKey();
    const text = question.value.trim();
    if (!key || !text || pending.has(key)) return;
    const entries = sessions.get(key) || [];
    const previous = entries.findLast((entry) => entry.response?.plan)?.response.plan;
    const previousQuestion = entries.findLast((entry) => entry.response)?.text || "";
    const turn = { text };
    sessions.set(key, [...entries.slice(-19), turn]);
    pending.add(key);
    question.value = "";
    renderChat();
    try {
      turn.response = await api(home() + "/" + encodeURIComponent(source.value) + "/chat", {
        method: "POST", data: {
          question: text, source_version: version, previous, previous_question: previousQuestion,
          model: event.submitter === draft ? model.value : "local", draft: event.submitter === draft,
        },
      });
    } catch (error) {
      turn.error = error.message;
    } finally {
      pending.delete(key);
      if (sessionKey() === key) renderChat();
    }
  });
  byId("python-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!workspace || python.disabled) return;
    const owner = workspace;
    const ownerSource = source.value;
    const ownerVersion = version;
    const message = byId("python-status");
    const text = byId("python-result");
    pythonRunning = true;
    syncControls();
    text.hidden = true;
    message.textContent = "Running in the local sandbox…";
    try {
      const result = await api(home() + "/python", { method: "POST", data: {
        code: pythonCode.value, source_id: currentType === "dataset" ? source.value : null,
        source_version: currentType === "dataset" ? version : null,
      } });
      if (workspace !== owner || source.value !== ownerSource || version !== ownerVersion) return;
      message.textContent = { completed: "Python completed.", failed: "Python exited with an error.",
        timeout: "Python exceeded its time limit.", output_limit: "Python reached its output limit." }[result.status];
      text.textContent = result.output || "No output.";
      text.hidden = false;
    } catch (error) {
      if (workspace === owner && source.value === ownerSource && version === ownerVersion) {
        message.textContent = error.message;
      }
    } finally {
      pythonRunning = false;
      syncControls();
    }
  });

  return {
    open(id, section) {
      if (id !== workspace) {
        workspace = id;
        source.replaceChildren();
        byId("python-code").value = "";
        byId("python-result").hidden = true;
        currentType = "";
        output.replaceChildren();
        profile.hidden = true;
        renderChat();
      }
      view = section;
      void load();
    },
    models(values) {
      const selected = model.value;
      model.replaceChildren(...Object.entries(values).map(([id, item]) => new Option(item.label, id)));
      if (Object.hasOwn(values, selected)) model.value = selected;
      byId("analysis-model-note").hidden = model.value !== "openai-sol";
    },
  };
}
