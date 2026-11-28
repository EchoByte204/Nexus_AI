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

export function createAnalysisWorkspace(api) {
  let workspace = "";
  let view = "";
  let request;
  let currentType;
  const source = byId("analysis-source");
  const status = byId("analysis-status");
  const output = byId("analysis-profile");
  const python = byId("run-python");

  function home() {
    return "/workspaces/" + encodeURIComponent(workspace) + "/analysis";
  }

  async function inspect(id, signal) {
    if (!id) return;
    currentType = "";
    status.textContent = "Analyzing source…";
    try {
      const data = await api(home() + "/" + encodeURIComponent(id), { signal });
      if (signal?.aborted || source.value !== id) return;
      currentType = data.kind;
      renderProfile(data, output, !python.disabled);
      status.textContent = "";
    } catch (error) {
      if (!signal?.aborted && source.value === id) {
        status.textContent = error.message;
        output.replaceChildren();
      }
    }
  }

  async function load() {
    request?.abort();
    if (!workspace || view !== "data-analysis") return;
    const controller = new AbortController();
    request = controller;
    source.disabled = true;
    status.textContent = "Loading analysis sources…";
    try {
      const settings = await api(home(), { signal: controller.signal });
      if (controller.signal.aborted) return;
      const previous = source.value;
      source.replaceChildren(...settings.sources.map((item) => new Option(item.name, item.id)));
      if (settings.sources.some((item) => item.id === previous)) source.value = previous;
      source.disabled = !settings.sources.length;
      python.disabled = !settings.python_configured;
      byId("python-status").textContent = settings.python_configured
        ? "The selected dataset is available as rows and columns."
        : "Configure a trusted local Docker image to enable Python execution.";
      if (source.disabled) {
        status.textContent = "Add a CSV, JSON, or source code file in Knowledge Base.";
        output.replaceChildren();
      } else {
        await inspect(source.value, controller.signal);
      }
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = error.message;
    }
  }

  source.addEventListener("change", () => void inspect(source.value, request?.signal));
  byId("python-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!workspace || python.disabled) return;
    const owner = workspace;
    const message = byId("python-status");
    const text = byId("python-result");
    python.disabled = true;
    text.hidden = true;
    message.textContent = "Running in the local sandbox…";
    try {
      const result = await api(home() + "/python", { method: "POST", data: {
        code: byId("python-code").value, source_id: currentType === "dataset" ? source.value : null,
      } });
      if (workspace !== owner) return;
      message.textContent = { completed: "Python completed.", failed: "Python exited with an error.",
        timeout: "Python exceeded its time limit.", output_limit: "Python reached its output limit." }[result.status];
      text.textContent = result.output || "No output.";
      text.hidden = false;
    } catch (error) {
      if (workspace === owner) message.textContent = error.message;
    } finally {
      if (workspace === owner) python.disabled = false;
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
      }
      view = section;
      void load();
    },
  };
}
