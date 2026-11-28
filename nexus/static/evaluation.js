import { markCurrentSection, renderNavigation } from "./navigation.js";

const byId = (id) => document.getElementById(id);
const navigation = byId("section-navigation");
const navigationToggle = byId("toggle-navigation");
const mobile = window.matchMedia("(max-width: 720px)");
renderNavigation(navigation);
const labLink = markCurrentSection(navigation, "evaluation");

function setNavigationOpen(open, restoreFocus = false) {
  byId("evaluation-shell").classList.toggle("sources-open", open);
  byId("main").inert = open;
  navigationToggle.setAttribute("aria-expanded", String(open));
  navigationToggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
  if (open) labLink.focus();
  else if (restoreFocus) navigationToggle.focus();
}

navigationToggle.addEventListener("click", () => setNavigationOpen(navigationToggle.getAttribute("aria-expanded") === "false"));
byId("navigation-backdrop").addEventListener("click", () => setNavigationOpen(false, true));
labLink.addEventListener("click", (event) => {
  if (!mobile.matches || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  setNavigationOpen(false, true);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && navigationToggle.getAttribute("aria-expanded") === "true") setNavigationOpen(false, true);
});
mobile.addEventListener("change", () => setNavigationOpen(false));
document.querySelector(".skip").addEventListener("click", () => setNavigationOpen(false));

const runButton = byId("run");
const exportButton = byId("export-run");
const filter = byId("case-filter");
const method = byId("report-retriever");
const datasetPicker = byId("benchmark-dataset");
const outcomes = {
  complete: "Found all evidence",
  partial: "Partial match",
  miss: "Missed evidence",
  correct_abstention: "Correctly returned nothing",
  false_positive: "Returned unrelated evidence",
};
const gaps = new Set(["partial", "miss", "false_positive"]);
let currentRun;
let comparison;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function passageColumn(label, entries, correct) {
  const section = node("section", "", "passage-column");
  section.append(node("h3", label));
  if (!entries.length) {
    section.append(node("p", "No passages.", "case-empty"));
    return section;
  }
  const list = node("ol", "", "passage-results");
  entries.forEach((entry, index) => {
    const item = node("li");
    const prefix = correct ? `#${index + 1} · ` : "";
    item.append(node("strong", `${prefix}${entry.source}`), node("span", entry.location, "passage-location"));
    if (correct) item.append(node("span", correct.has(entry.id) ? "Relevant" : "Off target", "passage-rating"));
    item.append(node("p", entry.text));
    list.append(item);
  });
  section.append(list);
  return section;
}

function renderCases() {
  if (!currentRun) return;
  const results = byId("benchmark-cases");
  const cases = currentRun.cases.filter((entry) => {
    if (filter.value === "all") return true;
    if (filter.value === "gaps") return gaps.has(entry.outcome);
    return entry.category === filter.value;
  });
  results.replaceChildren();
  if (!cases.length) {
    results.append(node("p", "No questions match this filter.", "case-empty"));
    return;
  }
  for (const entry of cases) {
    const row = node("details", "", "benchmark-case");
    const summary = node("summary");
    const question = node("div", "", "case-question");
    question.append(
      node("strong", entry.question),
      node("span", `${entry.category} · ${entry.latency_ms.toFixed(2)} ms`),
    );
    if (entry.adaptive) {
      const passes = entry.adaptive.passes;
      question.append(node("span", passes === 2 ? "Second search used" : "Single search"));
    }
    const outcome = node("span", outcomes[entry.outcome], `outcome${gaps.has(entry.outcome) ? " outcome-gap" : ""}`);
    summary.append(question, outcome);
    const columns = node("div", "", "case-columns");
    columns.append(
      passageColumn("Expected evidence", entry.expected),
      passageColumn("Retrieved passages", entry.retrieved, new Set(entry.expected.map((item) => item.id))),
    );
    row.append(summary, columns);
    results.append(row);
  }
}

function renderReport() {
  const { dataset, metrics, retriever } = currentRun;
  byId("run-details").textContent = `${dataset.title} · ${retriever.label} · ${dataset.questions} questions across ${dataset.passages} passages`;
  const cards = [
    ["Recall @3", `${(metrics.recall_at_3 * 100).toFixed(1)}%`],
    ["Precision @3", `${(metrics.precision_at_3 * 100).toFixed(1)}%`],
    ["MRR @3", metrics.mrr_at_3.toFixed(3)],
    ["nDCG @3", metrics.ndcg_at_3.toFixed(3)],
    ["Correct abstentions", `${metrics.correct_abstentions}/${metrics.unanswerable_questions}`],
    ["Median search", `${metrics.median_retrieval_ms.toFixed(2)} ms`],
  ];
  if (metrics.second_searches !== undefined) cards.push(["Second searches", `${metrics.second_searches}/${dataset.questions}`]);
  byId("metrics").replaceChildren(...cards.map(([label, value]) => {
    const card = node("div", "", "metric");
    card.append(node("dt", label), node("dd", value));
    return card;
  }));
  byId("run-report").hidden = false;
  exportButton.hidden = false;
  renderCases();
}

function renderComparison() {
  const rows = comparison.runs.map(({ retriever, metrics }) => {
    const row = node("tr");
    const name = node("th", retriever.label);
    name.scope = "row";
    row.append(
      name,
      node("td", `${(metrics.recall_at_3 * 100).toFixed(1)}%`),
      node("td", metrics.mrr_at_3.toFixed(3)),
      node("td", `${metrics.correct_abstentions}/${metrics.unanswerable_questions}`),
      node("td", `${metrics.median_retrieval_ms.toFixed(2)} ms`),
    );
    return row;
  });
  byId("comparison-metrics").replaceChildren(...rows);
  method.replaceChildren(...comparison.runs.map(({ retriever }) => new Option(retriever.label, retriever.id)));
  method.disabled = comparison.runs.length === 1;
  currentRun = comparison.runs[0];
  renderReport();
}

runButton.addEventListener("click", async () => {
  const status = byId("run-status");
  runButton.disabled = true;
  datasetPicker.disabled = true;
  status.classList.remove("error");
  status.textContent = "Running benchmark…";
  try {
    const query = new URLSearchParams({ dataset: datasetPicker.value });
    const response = await fetch(`/api/evaluation/comparison?${query}`, { method: "POST" });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "The benchmark could not run. Try again.");
    }
    comparison = await response.json();
    renderComparison();
    status.textContent = comparison.runs.length === 1
      ? "Keyword benchmark complete. The local model is required for semantic and hybrid comparison."
      : `Compared ${comparison.runs.length} methods on ${currentRun.dataset.questions} questions.`;
  } catch (error) {
    status.classList.add("error");
    status.textContent = error.message;
  } finally {
    runButton.disabled = false;
    datasetPicker.disabled = false;
  }
});

exportButton.addEventListener("click", () => {
  if (!comparison) return;
  const file = new Blob([JSON.stringify(comparison, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(file);
  const link = node("a");
  link.href = url;
  link.download = `${currentRun.dataset.id}-comparison.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

filter.addEventListener("change", renderCases);
method.addEventListener("change", () => {
  currentRun = comparison.runs.find((run) => run.retriever.id === method.value);
  renderReport();
});
datasetPicker.addEventListener("change", () => {
  comparison = undefined;
  currentRun = undefined;
  byId("run-report").hidden = true;
  exportButton.hidden = true;
  byId("run-status").textContent = "";
});
