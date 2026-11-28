const byId = (id) => document.getElementById(id);
const runs = new Map();
const models = byId("benchmark-model");
const runButton = byId("run-answer-benchmark");
const exportButton = byId("export-answer-benchmark");
const status = byId("answer-benchmark-status");

function node(tag, text = "", className = "") {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function render() {
  const report = byId("answer-benchmark-results");
  report.replaceChildren();
  for (const run of runs.values()) {
    const section = node("section");
    const values = run.metrics;
    section.append(node("h2", run.model), node("p", [
      values.passed + "/" + values.total + " passed",
      values.abstentions + " correct abstentions",
      values.median_latency_ms.toFixed(0) + " ms median",
      (values.input_tokens + values.output_tokens) + " reported tokens",
    ].join(" · "), "format-help"));
    for (const result of run.cases) {
      const details = node("details", "", "answer-benchmark-case");
      details.append(node("summary", (result.passed ? "Passed" : "Missed") + " · " + result.question));
      details.append(node("p", "Expected: " + (result.expected.join(", ") || "abstention")));
      details.append(node("p", "Result: " + result.status));
      for (const claim of result.claims) details.append(node("p", claim.text + " [" + claim.ref + "]"));
      section.append(details);
    }
    report.append(section);
  }
  exportButton.hidden = runs.size === 0;
}

byId("answer-benchmark-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const choice = models.value;
  runButton.disabled = true;
  models.disabled = true;
  status.classList.remove("error");
  status.textContent = "Running six synthetic answer cases…";
  try {
    const response = await fetch("/api/evaluation/answers?" + new URLSearchParams({ model: choice }), { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "The benchmark could not run.");
    runs.set(choice, data);
    render();
    status.textContent = "Benchmark complete.";
  } catch (error) {
    status.classList.add("error");
    status.textContent = error.message;
  } finally {
    runButton.disabled = false;
    models.disabled = false;
  }
});

exportButton.addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify([...runs.values()], null, 2)], { type: "application/json" }));
  const link = node("a");
  link.href = url;
  link.download = "nexus-answer-benchmarks.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

fetch("/api/generation").then((response) => response.json()).then(({ models: available }) => {
  if (!available) return;
  models.replaceChildren(...Object.entries(available).map(([id, spec]) => new Option(spec.label, id, id === "local")));
}).catch(() => { /* The local benchmark remains selectable. */ });
