import { createAnalysisWorkspace } from "./analysis.js";
import { createGraphExplorer } from "./graph.js";
import { createUploadHistory } from "./ingestion.js";
import { currentSection, markCurrentSection, renderNavigation } from "./navigation.js";
import { createResearchWorkspace } from "./research.js";

const byId = (id) => document.getElementById(id);
const select = byId("workspace-select");
const add = byId("add-sources");
const picker = byId("upload");
const question = byId("question");
const ask = byId("ask");
const thread = byId("thread");
const conversation = byId("conversation");
const workspaceForm = byId("workspace-form");
const conversationList = byId("conversation-list");
const conversationForm = byId("conversation-form");
const sidebarToggle = byId("toggle-sources");
const layout = byId("workspace-shell");
const navigation = byId("section-navigation");
const inspector = byId("inspector");
const inspectorToggle = byId("toggle-inspector");
const inspectorBody = byId("inspector-body");
const evidencePanel = byId("inspector-evidence");
const inspectorTabs = [...byId("inspector-tabs").querySelectorAll('[role="tab"]')];
const narrow = window.matchMedia("(max-width: 1050px)");
const mobile = window.matchMedia("(max-width: 720px)");
const searchSettings = byId("search-settings");
const mode = byId("mode");
const strategy = byId("strategy");
const evidenceSize = byId("evidence-size");
const answerFormat = byId("answer-format");
const answerModel = byId("answer-model");
const recapPanel = byId("conversation-recap");
const overviewNumber = new Intl.NumberFormat();
const methodNames = {
  bm25: "Keyword (BM25)", dense: "Semantic", hybrid: "Hybrid", reranked: "Reranked hybrid", adaptive: "Adaptive",
};
const plannedSections = {
};

let workspaces = [];
let workspace = "";
let threads = [];
let activeThread = "";
let renaming = false;
let revision = 0;
let sources = [];
let exchanges = [];
let saved = [];
let activeSection = "ai-chat";
let desktopDetails = true;
let inspectedExchange = null;
let inspectorOrigin = inspectorToggle;
let recapRequest = 0;
let ready = false;
const uploads = new Set();
const searches = new Map();
const deletingConversations = new Set();
const preference = "nexus.active-workspace";

async function api(path, { data, ...options } = {}) {
  const response = await fetch(`/api${path}`, {
    ...options,
    ...(data === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || `Request failed (${response.status}).`);
  }
  return response.status === 204 ? undefined : response.json();
}

async function streamAnswer(path, data, onEvent) {
  const response = await fetch(`/api${path}/stream`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  });
  if (!response.ok || !response.body) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || "Could not start the answer stream.");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let remaining = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      remaining += value;
      let end;
      while ((end = remaining.indexOf("\n")) >= 0) {
        const event = JSON.parse(remaining.slice(0, end));
        remaining = remaining.slice(end + 1);
        if (event.type === "done") return event.exchange;
        if (event.type === "error") throw new Error(event.detail);
        onEvent(event);
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  throw new Error("The answer stream ended early. The conversation may contain the saved answer.");
}

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#icon-${name}`);
  svg.append(use);
  return svg;
}

function status(id, text = "", error = false) {
  const element = byId(id);
  element.textContent = text;
  element.classList.toggle("error", error);
}

function renderModelSettings({ local_available: local, models, openai }) {
  byId("settings-model-status").textContent = local
    ? `${models.local.label} is ready.`
    : "The local model is offline. Document excerpts and dataset calculations are available.";
  byId("settings-hosted-status").textContent = openai.configured
    ? `Configured. USD ${(openai.used_microusd / 1e6).toFixed(3)} reserved or used of the USD ${(openai.cap_microusd / 1e6).toFixed(2)} budget.`
    : "Hosted inference is unavailable.";
  analysisWorkspace.models(models);
}

async function refreshRuntimeSettings() {
  const refresh = byId("refresh-settings");
  if (refresh.disabled) return;
  refresh.disabled = true;
  status("settings-status", "Checking local configuration…");
  try {
    const state = await api("/settings");
    renderModelSettings(state.generation);
    byId("settings-retrieval").replaceChildren(...Object.entries(methodNames).map(([id, label]) => {
      const row = node("li");
      row.append(node("span", label), node("strong", state.retrieval[id] ? "Available" : "Needs local models"));
      return row;
    }));
    byId("settings-python-status").textContent = state.python_configured
      ? "Docker CLI and a digest-pinned image setting detected. The engine and image are checked when you run code."
      : "Python execution needs Docker and a digest-pinned image setting.";
    const limits = state.limits;
    const mib = (bytes) => `${bytes / 1024 ** 2} MiB`;
    byId("settings-limits").replaceChildren(...[
      ["Source files", overviewNumber.format(limits.sources)],
      ["Indexed passages", overviewNumber.format(limits.passages)],
      ["Retained originals", mib(limits.original_bytes)],
      ["Single upload", mib(limits.file_bytes)],
      ["Active uploads", String(limits.queued_uploads)],
      ["Dataset profiling", `${mib(limits.dataset_bytes)} · ${overviewNumber.format(limits.dataset_rows)} rows · ${limits.dataset_columns} columns`],
      ["Sandbox execution", `${mib(limits.python_bytes)} input · ${limits.python_seconds} seconds`],
    ].flatMap(([label, value]) => [node("dt", label), node("dd", value)]));
    status("settings-status");
  } catch (error) {
    status("settings-status", error.message, true);
  } finally {
    refresh.disabled = false;
  }
}

function path(id, resource) {
  return `/workspaces/${id}/${resource}`;
}

function historyPath(id, threadId = activeThread) {
  return path(id, `conversation?${new URLSearchParams({ thread: threadId })}`);
}

function threadPreference(id) {
  return `nexus.conversation.${id}`;
}

function download(id, source, version, text) {
  const link = node("a", text, "text-action");
  link.href = `/api${path(id, `sources/${source}/versions/${version}`)}`;
  return link;
}

function openExchange(exchangeId, chunk) {
  const exchange = byId(`exchange-${exchangeId}`);
  if (!exchange) return;
  if (chunk) {
    showEvidence(exchangeId, chunk);
    return;
  }
  if (narrow.matches) setInspectorOpen(false);
  exchange.querySelector("h2").focus({ preventScroll: true });
  exchange.scrollIntoView({ block: "center" });
}

function saveButton(id, citation) {
  const button = node("button", "", "text-action passage-save");
  button.type = "button";
  button.dataset.savePassage = citation.id;
  button.addEventListener("click", async () => {
    if (saved.some((entry) => entry.id === citation.id)) {
      selectInspectorTab(byId("tab-saved"));
      const item = byId(`saved-${citation.id}`);
      if (item) {
        item.open = true;
        item.querySelector("summary").focus();
      }
      return;
    }
    await changeSaved(id, citation.id, "PUT", {}, button, "Passage saved.");
  });
  button.textContent = saved.some((entry) => entry.id === citation.id) ? "View saved passage" : "Save passage";
  return button;
}

async function changeSaved(id, chunk, method, data, control, text) {
  const feedbackId = control.matches("[data-save-passage]") ? "inspector-feedback" : "saved-status";
  control.disabled = true;
  try {
    await api(path(id, `saved-evidence/${chunk}`), { method, data });
    const latest = await api(path(id, "saved-evidence"));
    if (workspace !== id) return;
    saved = latest;
    renderSaved(id);
    if (byId(feedbackId)) status(feedbackId, text);
  } catch (error) {
    if (workspace === id && byId(feedbackId)) status(feedbackId, error.message, true);
  } finally {
    control.disabled = false;
  }
}

function renderSaved(id) {
  const list = byId("saved-list");
  const count = byId("saved-count");
  const open = new Set([...list.querySelectorAll("details[open]")].map((entry) => entry.id));
  const keys = new Set(saved.map((entry) => entry.id));
  count.hidden = !saved.length;
  count.textContent = saved.length;
  byId("overview-saved").textContent = ready ? overviewNumber.format(saved.length) : "—";
  list.replaceChildren();
  if (!saved.length) list.append(node("p", "Save a cited passage to keep it here with your notes.", "inspector-empty"));
  for (const entry of saved) {
    const item = node("details", "", "saved-passage");
    item.id = `saved-${entry.id}`;
    item.open = open.has(item.id);
    item.append(node("summary", entry.name));
    const version = `${entry.location} · Version ${entry.version}${entry.older_version ? " · Older version" : ""}`;
    item.append(node("p", version, "format-help"), node("blockquote", entry.body));
    const form = node("form");
    const label = node("label", "Note", "label");
    const note = node("textarea");
    note.id = `saved-note-${entry.id}`;
    note.maxLength = 600;
    note.rows = 2;
    note.placeholder = "Why save this passage?";
    note.value = entry.note;
    label.htmlFor = note.id;
    const actions = node("div", "", "saved-actions");
    const save = node("button", "Save note", "button");
    save.type = "submit";
    const remove = node("button", "Remove saved passage", "text-action");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (entry.note && !window.confirm("Remove this saved passage and its note?")) return;
      await changeSaved(id, entry.id, "DELETE", undefined, remove, "Saved passage removed.");
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      await changeSaved(id, entry.id, "PUT", { note: note.value }, save, "Note saved.");
    });
    actions.append(save, remove);
    form.append(label, note, actions);
    item.append(download(id, entry.source_id, entry.version, `Download version ${entry.version}`), form);
    list.append(item);
  }
  for (const button of evidencePanel.querySelectorAll("[data-save-passage]")) {
    button.textContent = keys.has(button.dataset.savePassage) ? "View saved passage" : "Save passage";
  }
}

async function loadRecap() {
  const request = ++recapRequest;
  if (!ready || !exchanges.length) {
    recapPanel.replaceChildren(node("p", "Recent questions and cited excerpts will appear here.", "inspector-empty"));
    return;
  }
  recapPanel.replaceChildren(node("p", "Loading recap…", "status"));
  try {
    const result = await api(path(workspace, `conversations/${activeThread}/recap`));
    if (request !== recapRequest) return;
    const questions = node("ul", "", "recap-questions");
    for (const entry of result.questions) {
      const row = node("li");
      const link = node("button", entry.question, "text-action");
      link.type = "button";
      link.addEventListener("click", () => openExchange(entry.id));
      row.append(link);
      questions.append(row);
    }
    const passages = node("ul", "", "recap-passages");
    for (const entry of result.evidence) {
      const row = node("li");
      const link = node("button", `${entry.name} · ${entry.location}`, "text-action");
      link.type = "button";
      link.addEventListener("click", () => openExchange(entry.exchange_id, entry.id));
      row.append(node("p", entry.excerpt), link);
      passages.append(row);
    }
    recapPanel.replaceChildren(
      node("h3", "Recent questions"), questions,
      node("h3", "Cited excerpts"),
      result.evidence.length ? passages : node("p", "No cited passages are available.", "status"),
    );
  } catch (error) {
    if (request === recapRequest) recapPanel.replaceChildren(node("p", error.message, "status error"));
  }
}

function contextDetails(id, exchange) {
  const context = exchange.context;
  const details = node("details", "", "context-details");
  details.append(node("summary", `Evidence details · ${context.visible} included`));
  const panel = node("div", "", "context-panel");
  panel.append(node("p", `At retrieval: ${context.used} of ${context.limit} ${context.unit} used.`));
  const list = node("ul", "", "context-list");
  const feedback = node("p", "", "context-feedback");
  feedback.setAttribute("role", "status");
  panel.append(list, feedback);
  details.append(panel);
  let loaded = false;
  let loading = false;
  details.addEventListener("toggle", async () => {
    if (!details.open || loading || loaded) return;
    loading = true;
    feedback.textContent = "Loading evidence…";
    try {
      const result = await api(path(id, `conversation/${exchange.id}/evidence-context`));
      const labels = {
        included: "Included",
        over_budget: "Would exceed limit",
        unavailable: "Source no longer available",
      };
      for (const entry of result.entries) {
        const item = node("li");
        const title = entry.name ? `${entry.name} · ${entry.location} · Version ${entry.version}` : "";
        item.append(node("strong", entry.ref), node("span", title), node("span", labels[entry.status], "context-state"));
        list.append(item);
      }
      feedback.textContent = result.entries.length ? "" : "Search returned no passages.";
      loaded = true;
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      loading = false;
    }
  });
  return details;
}

function adaptiveDetails(trace) {
  const messages = {
    strong_match: "The first search found a strong match.",
    weak_match: "The first match was weak, so NEXUS searched again.",
    no_match: "The first search found no relevant passage, so NEXUS searched again.",
    limited_sources: "The first search found evidence in only one source, so NEXUS searched again.",
    no_sources: "Add sources to make this workspace searchable.",
    needs_context: "Name the subject or ask in the conversation where it came up.",
  };
  const details = node("details", "", "context-details");
  const count = ["No search", "1 search", "2 searches"][trace.passes];
  details.append(node("summary", `Search activity · ${count}`));
  const panel = node("div", "", "context-panel");
  panel.append(node("p", messages[trace.reason]));
  if (trace.used_context) panel.append(node("p", "Used a related question from this conversation."));
  if (trace.rewrite) panel.append(node("p", `Second search used: ${trace.rewrite}`));
  if (trace.retry_failed) {
    panel.append(node("p", "The second search could not finish."));
  } else if (trace.passes === 2) {
    const noun = trace.new_candidates === 1 ? "passage" : "passages";
    panel.append(node("p", `${trace.new_candidates} additional ${noun} checked against your question.`));
  }
  details.append(panel);
  return details;
}

function setSourcesOpen(open) {
  if (open && mobile.matches) setInspectorOpen(false);
  sidebarToggle.setAttribute("aria-expanded", String(open && mobile.matches));
  sidebarToggle.setAttribute("aria-label", open && mobile.matches ? "Close navigation" : "Open navigation");
  layout.classList.toggle("sources-open", open && mobile.matches);
  syncPaneAvailability();
}

function setInspectorOpen(open, restoreFocus = false) {
  open = open && activeSection === "ai-chat";
  if (activeSection === "ai-chat" && !narrow.matches) desktopDetails = open;
  if (open && narrow.matches) setSourcesOpen(false);
  inspectorToggle.setAttribute("aria-expanded", String(open));
  layout.classList.toggle("inspector-open", open);
  syncPaneAvailability();
  if (!open && restoreFocus) {
    (inspectorOrigin?.isConnected ? inspectorOrigin : inspectorToggle).focus({ preventScroll: true });
  }
}

function showSection(focus = false) {
  const previous = activeSection;
  activeSection = currentSection();
  const link = markCurrentSection(navigation, activeSection);
  const description = plannedSections[activeSection];
  const visible = byId(description ? "planned-view" : `${activeSection}-view`);
  if (description) {
    byId("planned-title").textContent = link.textContent;
    byId("planned-description").textContent = description;
  }
  for (const section of byId("main").children) section.hidden = section !== visible;
  byId("conversation-control").hidden = activeSection !== "ai-chat";
  if (previous !== activeSection || !focus) {
    setInspectorOpen(activeSection === "ai-chat" && !narrow.matches && desktopDetails);
  }
  document.title = `Nexus AI · ${link.textContent}`;
  if (activeSection === "knowledge-graph") graphExplorer.open(workspace);
  if (activeSection === "settings") void refreshRuntimeSettings();
  researchWorkspace.open(workspace, activeSection);
  analysisWorkspace.open(workspace, activeSection);
  uploadHistory.open(workspace, activeSection);
  if (focus) {
    setSourcesOpen(false);
    visible.querySelector("h1").focus({ preventScroll: true });
  }
}

function syncPaneAvailability() {
  const evidenceOverlay = narrow.matches && layout.classList.contains("inspector-open");
  const sidebarOverlay = mobile.matches && layout.classList.contains("sources-open");
  byId("main").inert = evidenceOverlay || sidebarOverlay;
  byId("sidebar").inert = evidenceOverlay;
}

function selectInspectorTab(tab, focus = false) {
  const changed = tab.getAttribute("aria-selected") !== "true";
  for (const entry of inspectorTabs) {
    const selected = entry === tab;
    entry.setAttribute("aria-selected", String(selected));
    entry.tabIndex = selected ? 0 : -1;
    byId(entry.getAttribute("aria-controls")).hidden = !selected;
  }
  if (changed) inspectorBody.scrollTop = 0;
  if (changed && tab.id === "tab-recap") void loadRecap();
  if (focus) tab.focus();
}

function closeOverlay() {
  if (narrow.matches && layout.classList.contains("inspector-open")) {
    setInspectorOpen(false, true);
  } else if (layout.classList.contains("sources-open")) {
    setSourcesOpen(false);
    sidebarToggle.focus();
  }
}

function selectFiles() {
  if (add.disabled) return;
  picker.click();
}

function syncButtons() {
  select.disabled = !workspaces.length;
  byId("new-conversation").disabled = !threads.length;
  const active = threads.find((entry) => entry.id === activeThread);
  byId("conversation-menu").hidden = !active;
  byId("rename-conversation").disabled = !active;
  byId("delete-conversation").hidden = !active || Boolean(active.is_default);
  byId("delete-conversation").disabled = deletingConversations.has(activeThread);
  for (const remove of conversationList.querySelectorAll("[data-delete-thread]")) {
    remove.disabled = deletingConversations.has(remove.dataset.deleteThread);
  }
  add.disabled = !ready || uploads.has(workspace);
  byId("attach-sources").disabled = add.disabled;
  question.disabled = !ready || !activeThread;
  ask.disabled = question.disabled || !question.value.trim() || searches.has(activeThread);
}

function renderOverviewSources(id) {
  byId("overview-sources").textContent = ready ? overviewNumber.format(sources.length) : "—";
  const passages = sources.reduce((total, source) => total + source.passages, 0);
  byId("overview-passages").textContent = ready ? overviewNumber.format(passages) : "—";
  status("overview-recent-status", ready ? (sources.length ? "" : "No sources indexed yet.") : "Loading sources…");
  const list = byId("overview-recent-sources");
  list.replaceChildren();
  if (!ready) return;
  const recent = [...sources].sort((left, right) => right.created.localeCompare(left.created)).slice(0, 4);
  for (const source of recent) {
    const row = node("li");
    const file = node("span", "", "file-icon");
    file.append(icon("file"));
    const info = node("div", "", "source-info");
    const original = download(id, source.id, source.version, source.name);
    original.setAttribute("aria-label", `Download ${source.name}, version ${source.version}`);
    original.title = source.name;
    const count = overviewNumber.format(source.passages);
    const label = source.passages === 1 ? "passage" : "passages";
    info.append(original, node("span", `Version ${source.version} · ${count} ${label}`));
    row.append(file, info);
    list.append(row);
  }
}

function renderSources(id) {
  const list = byId("source-list");
  const count = byId("source-count");
  count.hidden = !ready;
  count.textContent = sources.length;
  renderOverviewSources(id);
  list.replaceChildren();
  if (ready && !sources.length) list.append(node("li", "No sources uploaded yet.", "format-help"));
  for (const source of sources) {
    const item = node("li", "", "source");
    const file = node("span", "", "file-icon");
    file.append(icon("file"));
    const info = node("div", "", "source-info");
    const title = node("strong", source.name);
    title.title = source.name;
    const passageLabel = source.passages === 1 ? "passage" : "passages";
    info.append(title, node("span", `Version ${source.version} · ${source.passages} ${passageLabel}`));
    const menu = node("details", "", "source-menu");
    menu.setAttribute("name", "source-actions");
    const trigger = node("summary", "···");
    trigger.setAttribute("aria-label", `Actions for ${source.name}`);
    const actions = node("div", "", "source-actions");
    const remove = node("button", "Delete source", "text-action danger");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      menu.open = false;
      if (!window.confirm(`Delete ${source.name} and all its versions?`)) {
        trigger.focus();
        return;
      }
      const view = revision;
      try {
        await api(path(id, `sources/${source.id}`), { method: "DELETE" });
        graphExplorer.invalidate(id);
        if (view !== revision) return;
        await refresh(id, view);
        if (view === revision) {
          status("workspace-status", `Deleted ${source.name}.`);
          add.focus();
        }
      } catch (error) {
        if (view === revision) status("workspace-status", error.message, true);
      }
    });
    actions.append(download(id, source.id, source.version, "Download original"), remove);
    menu.append(trigger, actions);
    item.append(file, info, menu);
    list.append(item);
  }
}

function showEvidence(exchangeId, chunk) {
  if (!exchanges.some((entry) => entry.id === exchangeId)) return;
  if (!inspector.contains(document.activeElement)) inspectorOrigin = document.activeElement;
  setInspectorOpen(true);
  selectInspectorTab(byId("tab-evidence"));
  if (inspectedExchange !== exchangeId) {
    inspectedExchange = exchangeId;
    inspectorBody.scrollTop = 0;
    renderInspector(workspace);
  }
  const citation = chunk && [...evidencePanel.querySelectorAll("[data-passage]")].find(
    (entry) => entry.dataset.passage === chunk,
  );
  if (citation) {
    citation.open = true;
    const summary = citation.querySelector("summary");
    summary.focus({ preventScroll: true });
    summary.scrollIntoView({ block: "nearest" });
  } else {
    evidencePanel.focus({ preventScroll: true });
  }
}

function renderInspector(id) {
  const exchange = exchanges.find((entry) => entry.id === inspectedExchange && !entry.chat)
    || exchanges.findLast((entry) => !entry.chat);
  inspectedExchange = exchange?.id ?? null;
  for (const control of conversation.querySelectorAll("[data-evidence-for]")) {
    control.setAttribute("aria-current", String(control.dataset.evidenceFor === String(inspectedExchange)));
  }
  if (!exchange) {
    delete evidencePanel.dataset.exchange;
    const empty = node("div", "", "inspector-empty");
    empty.append(icon("file"), node("p", "Ask about your workspace sources to see evidence here."));
    evidencePanel.replaceChildren(empty);
    return;
  }
  const sameExchange = evidencePanel.dataset.exchange === String(exchange.id);
  const open = new Set(sameExchange ? [...evidencePanel.querySelectorAll("[data-passage][open]")].map(
    (entry) => entry.dataset.passage,
  ) : []);
  evidencePanel.dataset.exchange = exchange.id;
  const card = node("div", "", "inspected-question");
  const count = exchange.evidence.length;
  card.append(
    node("h3", exchange.question),
    node("p", `${methodNames[exchange.strategy] || methodNames.bm25} · ${count} ${count === 1 ? "passage" : "passages"}`),
  );
  const feedback = node("p", "", "status");
  feedback.id = "inspector-feedback";
  feedback.setAttribute("role", "status");
  evidencePanel.replaceChildren(card, feedback);
  if (exchange.context?.adaptive) evidencePanel.append(adaptiveDetails(exchange.context.adaptive));
  exchange.evidence.forEach((citation, index) => {
    const details = node("details", "", "citation");
    details.dataset.passage = citation.id;
    details.open = open.has(citation.id);
    const title = node("span");
    title.append(node("strong", citation.name, "citation-name"),
      node("span", `${citation.location} · Version ${citation.version}`, "citation-location"));
    const summary = node("summary");
    summary.append(node("span", citation.ref || String(index + 1), "citation-number"), title);
    const actions = node("div", "", "passage-actions");
    actions.append(download(id, citation.source_id, citation.version, `Download version ${citation.version}`),
      saveButton(id, citation));
    details.append(summary, node("blockquote", citation.body), actions);
    evidencePanel.append(details);
  });
  if (exchange.context) evidencePanel.append(contextDetails(id, exchange));
}

function citationButton(exchangeId, citation, label) {
  const button = node("button", label, "citation-link");
  button.type = "button";
  button.setAttribute("aria-label", `Open citation ${label}`);
  button.addEventListener("click", () => showEvidence(exchangeId, citation.id));
  return button;
}

function answerLabel() {
  const label = node("p", "", "answer-label");
  const mark = node("img", "", "brand-mark");
  mark.src = "/static/nexus-icon.svg";
  mark.alt = "";
  label.append(mark, node("span", "Nexus"));
  return label;
}

function renderConversation() {
  const pending = searches.get(activeThread);
  if (!exchanges.length && !pending) {
    const empty = node("div", "", "empty");
    const illustration = node("span", "", "empty-icon");
    illustration.append(icon("chat"));
    empty.append(illustration, node("h2", "How can I help?"));
    empty.append(node("p", sources.length
      ? "Ask a general question or ask about your sources. You can follow up in the same conversation."
      : "Ask a question to start a conversation. Add a source when you want to ask about a document."));
    if (!sources.length) {
      const start = node("button", "Add your first source", "button button-primary");
      start.type = "button";
      start.addEventListener("click", selectFiles);
      empty.append(start);
    } else {
      const actions = node("div", "", "empty-actions");
      const prompts = [{ label: "Summarize key points", question: "What are the main points in my sources?", mode: "answer" }];
      if (sources.length > 1) {
        prompts.push({ label: "Compare sources", question: "Where do my sources agree or differ?", mode: "compare" });
      }
      for (const prompt of prompts) {
        const button = node("button", prompt.label, "button");
        button.type = "button";
        button.addEventListener("click", () => {
          if (!question.value.trim()) {
            question.value = prompt.question;
            mode.value = prompt.mode;
            updateSearchLabel();
          }
          question.focus();
          syncButtons();
        });
        actions.append(button);
      }
      empty.append(actions);
    }
    conversation.replaceChildren(empty);
    return;
  }

  const cards = exchanges.map((exchange) => {
    const item = node("article", "", "exchange");
    item.id = `exchange-${exchange.id}`;
    item.append(node("h2", exchange.question));
    item.querySelector("h2").tabIndex = -1;
    if (exchange.follow_up_to && exchanges.some((entry) => entry.id === exchange.follow_up_to)) {
      const link = node("a", "Follow-up to earlier question", "follow-up-link");
      link.href = `#exchange-${exchange.follow_up_to}`;
      link.addEventListener("click", (event) => {
        event.preventDefault();
        openExchange(exchange.follow_up_to);
      });
      item.append(link);
    }
    const answer = node("div", "", "answer");
    answer.append(answerLabel());
    if (exchange.chat) {
      answer.append(node("p", exchange.chat.text, "chat-reply"));
      if (exchange.chat.model) {
        answer.append(node("p", `General answer · ${exchange.chat.model}`, "format-help"));
      }
    } else if (exchange.generated?.status === "answered") {
      const claims = node("ul", "", "generated-claims");
      for (const claim of exchange.generated.claims) {
        const line = node("li");
        line.append(node("span", claim.text));
        const citation = exchange.evidence.find((entry) => entry.ref === claim.ref);
        if (citation) line.append(citationButton(exchange.id, citation, claim.ref));
        claims.append(line);
      }
      answer.append(claims);
    } else if (exchange.generated) {
      const fallback = {
        insufficient: exchange.evidence.length ? "I couldn’t answer this from the selected evidence." : exchange.summary,
        unavailable: "The selected model couldn’t finish. Showing the retrieved evidence.",
        unverified: exchange.evidence.length
          ? "I couldn’t verify a generated answer. Here’s an excerpt from your sources."
          : "I couldn’t verify an answer against your sources.",
        source_removed: "A source used for this answer was removed.",
      };
      answer.append(node("p", fallback[exchange.generated.status] || exchange.summary, "answer-summary"));
    } else {
      answer.append(node("p", exchange.summary, "answer-summary"));
    }
    if (!exchange.chat && exchange.generated?.status !== "answered") {
      const passages = exchange.mode === "compare" ? exchange.evidence : exchange.evidence.slice(0, 1);
      for (const [index, citation] of passages.entries()) {
        const quote = node("p", `“${citation.quote || citation.body}”`, "evidence-quote");
        quote.append(citationButton(exchange.id, citation, citation.ref || String(index + 1)));
        answer.append(quote);
      }
    }
    if (exchange.context || exchange.evidence.length) {
      const actions = node("div", "", "answer-actions");
      const details = node("button", "", "button");
      details.type = "button";
      details.dataset.evidenceFor = exchange.id;
      details.setAttribute("aria-current", String(exchange.id === inspectedExchange));
      details.append(icon("panel"), node("span", "View evidence"));
      details.addEventListener("click", () => showEvidence(exchange.id));
      actions.append(details);
      answer.append(actions);
    }
    item.append(answer);
    return item;
  });
  if (pending) {
    const item = node("article", "", "exchange pending");
    item.id = "pending-question";
    const answer = node("div", "", "answer");
    answer.append(answerLabel(), node("p", pending.status, "answer-summary"));
    item.append(node("h2", pending.text), answer);
    cards.push(item);
  }
  conversation.replaceChildren(...cards);
}

async function refresh(id, view) {
  const [documents, history, pins] = await Promise.all([
    api(path(id, "sources")), api(historyPath(id)), api(path(id, "saved-evidence")),
  ]);
  if (view !== revision) return;
  sources = documents;
  exchanges = history;
  saved = pins;
  ready = true;
  renderSources(id);
  renderConversation();
  renderInspector(id);
  renderSaved(id);
  if (!recapPanel.hidden) void loadRecap();
  syncButtons();
}

async function openWorkspace(id) {
  const view = ++revision;
  workspace = id;
  threads = [];
  activeThread = "";
  updateConversationList();
  showConversationForm(false);
  try { localStorage.setItem(preference, id); } catch { /* Storage is optional. */ }
  ready = false;
  sources = [];
  exchanges = [];
  saved = [];
  renderSaved(id);
  resetInspector(id);
  select.value = id;
  const name = workspaces.find((entry) => entry.id === id).name;
  for (const label of ["workspace-title", "overview-workspace", "knowledge-workspace", "graph-workspace"]) {
    byId(label).textContent = name;
  }
  if (activeSection === "knowledge-graph") graphExplorer.open(id);
  researchWorkspace.open(id, activeSection);
  analysisWorkspace.open(id, activeSection);
  uploadHistory.open(id, activeSection);
  conversation.setAttribute("aria-busy", "true");
  conversation.replaceChildren(node("p", "Opening workspace…", "loading"));
  byId("question-form").reset();
  syncModelHelp();
  searchSettings.open = false;
  updateSearchLabel();
  status("workspace-status");
  status("workspace-selection-status");
  status("conversation-status");
  status("saved-status");
  status("question-status");
  renderSources(id);
  syncButtons();
  try {
    const results = await api(path(id, "conversations"));
    if (view !== revision) return;
    threads = results;
    let preferred;
    try { preferred = localStorage.getItem(threadPreference(id)); } catch { /* Storage is optional. */ }
    activeThread = (threads.find((entry) => entry.id === preferred) || threads[0]).id;
    updateConversationList();
    await refresh(id, view);
    if (view === revision) thread.scrollTop = thread.scrollHeight;
  } catch (error) {
    if (view !== revision) return;
    status("overview-recent-status", "Could not load workspace sources.", true);
    conversation.replaceChildren(node("p", error.message, "loading error"));
  } finally {
    if (view === revision) conversation.removeAttribute("aria-busy");
  }
}

function resetInspector(id) {
  recapRequest += 1;
  recapPanel.replaceChildren();
  inspectedExchange = null;
  selectInspectorTab(byId("tab-evidence"));
  inspectorBody.scrollTop = 0;
  renderInspector(id);
}

function focusActiveConversation() {
  if (mobile.matches) {
    setSourcesOpen(false);
    byId("conversation-title").focus({ preventScroll: true });
  } else {
    conversationList.querySelector('[aria-current="true"]')?.focus({ preventScroll: true });
  }
}

function updateConversationList() {
  const rows = threads.map((entry) => {
    const row = node("li", "", "conversation-item");
    const button = node("button", "", "conversation-row");
    button.type = "button";
    button.title = entry.title;
    button.setAttribute("aria-current", String(entry.id === activeThread));
    button.append(icon("chat"), node("span", entry.title));
    button.addEventListener("click", async () => {
      if (entry.id !== activeThread) await openConversation(entry.id);
      if (activeThread === entry.id) focusActiveConversation();
    });
    row.append(button);
    if (!entry.is_default) {
      const remove = node("button", "", "button button-quiet conversation-delete");
      remove.type = "button";
      remove.dataset.deleteThread = entry.id;
      remove.title = `Delete ${entry.title}`;
      remove.setAttribute("aria-label", remove.title);
      remove.append(icon("trash"));
      remove.addEventListener("click", () => void deleteConversation(entry, remove));
      row.append(remove);
    }
    return row;
  });
  conversationList.replaceChildren(...rows);
  byId("overview-conversations").textContent = threads.length ? overviewNumber.format(threads.length) : "—";
  byId("conversation-title").textContent = threads.find((entry) => entry.id === activeThread)?.title || "Conversation";
  syncButtons();
}

async function openConversation(id) {
  if (!threads.some((entry) => entry.id === id)) return;
  const view = ++revision;
  const selectedWorkspace = workspace;
  activeThread = id;
  try { localStorage.setItem(threadPreference(selectedWorkspace), id); } catch { /* Storage is optional. */ }
  ready = false;
  exchanges = [];
  resetInspector(selectedWorkspace);
  updateConversationList();
  byId("conversation-menu").open = false;
  searchSettings.open = false;
  question.value = "";
  status("question-status");
  status("conversation-status");
  showConversationForm(false);
  conversation.setAttribute("aria-busy", "true");
  conversation.replaceChildren(node("p", "Opening conversation…", "loading"));
  syncButtons();
  try {
    await refresh(selectedWorkspace, view);
    if (view === revision) thread.scrollTop = thread.scrollHeight;
  } catch (error) {
    if (view === revision) conversation.replaceChildren(node("p", error.message, "loading error"));
  } finally {
    if (view === revision) conversation.removeAttribute("aria-busy");
  }
}

function showConversationForm(open, entry = null) {
  conversationForm.hidden = !open;
  renaming = Boolean(entry);
  byId("new-conversation").setAttribute("aria-expanded", String(open && !entry));
  byId("save-conversation").textContent = entry ? "Save" : "Create";
  byId("conversation-name").value = entry?.title || "";
  if (open) byId("conversation-name").focus();
}

async function loadWorkspaces() {
  try {
    workspaces = await api("/workspaces");
    select.replaceChildren(...workspaces.map((entry) => new Option(entry.name, entry.id)));
    let preferred;
    try { preferred = localStorage.getItem(preference); } catch { /* Storage is optional. */ }
    const initial = workspaces.find((entry) => entry.id === preferred) || workspaces[0];
    if (!initial) throw new Error("No workspace is available. Create one to get started.");
    await openWorkspace(initial.id);
  } catch (error) {
    conversation.removeAttribute("aria-busy");
    status("overview-recent-status", "Could not load the workspace.", true);
    status("workspace-selection-status", error.message, true);
    const retry = node("button", "Retry", "button");
    retry.addEventListener("click", loadWorkspaces);
    conversation.replaceChildren(node("p", error.message, "loading error"), retry);
  }
}

function showWorkspaceForm(open) {
  workspaceForm.hidden = !open;
  byId("new-workspace").setAttribute("aria-expanded", String(open));
  if (open) byId("workspace-name").focus();
  else workspaceForm.reset();
}

sidebarToggle.addEventListener("click", () => {
  const open = sidebarToggle.getAttribute("aria-expanded") === "false";
  setSourcesOpen(open);
  if (open) navigation.querySelector('[aria-current="page"]').focus();
});
inspectorToggle.addEventListener("click", () => {
  inspectorOrigin = inspectorToggle;
  const open = inspectorToggle.getAttribute("aria-expanded") === "false";
  setInspectorOpen(open);
  if (open) inspectorTabs.find((tab) => tab.tabIndex === 0).focus();
});
byId("close-inspector").addEventListener("click", () => setInspectorOpen(false, true));
byId("pane-backdrop").addEventListener("click", closeOverlay);
narrow.addEventListener("change", () => setInspectorOpen(!narrow.matches && desktopDetails));
mobile.addEventListener("change", () => setSourcesOpen(false));
for (const tab of inspectorTabs) tab.addEventListener("click", () => selectInspectorTab(tab));
byId("inspector-tabs").addEventListener("keydown", (event) => {
  const index = inspectorTabs.indexOf(event.target);
  if (index < 0) return;
  const targets = {
    ArrowLeft: (index + inspectorTabs.length - 1) % inspectorTabs.length,
    ArrowRight: (index + 1) % inspectorTabs.length,
    Home: 0,
    End: inspectorTabs.length - 1,
  };
  const target = targets[event.key];
  if (target === undefined) return;
  event.preventDefault();
  selectInspectorTab(inspectorTabs[target], true);
});

document.addEventListener("click", (event) => {
  for (const menu of document.querySelectorAll(".search-settings[open], .conversation-menu[open], .source-menu[open]")) {
    if (!menu.contains(event.target)) menu.open = false;
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.defaultPrevented) return;
  const menu = document.querySelector(".search-settings[open], .conversation-menu[open], .source-menu[open]");
  if (menu) {
    menu.open = false;
    menu.querySelector("summary").focus();
    return;
  }
  if (!narrow.matches && inspector.contains(document.activeElement)) setInspectorOpen(false, true);
  else closeOverlay();
});

function updateSearchLabel() {
  byId("search-setting-label").textContent = mode.value === "compare"
    ? "Compare sources"
    : strategy.value === "bm25" ? "Search settings" : methodNames[strategy.value];
}

function syncModelHelp() {
  byId("model-help").hidden = answerModel.value === "local" || !answerModel.value;
}

answerModel.addEventListener("change", syncModelHelp);
mode.addEventListener("change", updateSearchLabel);
strategy.addEventListener("change", updateSearchLabel);
select.addEventListener("change", () => openWorkspace(select.value));
byId("new-conversation").addEventListener("click", () => showConversationForm(true));
byId("rename-conversation").addEventListener("click", () => {
  byId("conversation-menu").open = false;
  setSourcesOpen(true);
  showConversationForm(true, threads.find((entry) => entry.id === activeThread));
});
byId("cancel-conversation").addEventListener("click", () => {
  showConversationForm(false);
  byId("new-conversation").focus();
});
conversationForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const selectedWorkspace = workspace;
  const selectedThread = activeThread;
  const edit = renaming;
  const view = revision;
  const submit = byId("save-conversation");
  submit.disabled = true;
  try {
    const entry = await api(path(selectedWorkspace, edit ? `conversations/${selectedThread}` : "conversations"), {
      method: edit ? "PATCH" : "POST", data: { title: byId("conversation-name").value },
    });
    if (workspace !== selectedWorkspace) return;
    threads = edit ? threads.map((previous) => previous.id === entry.id ? entry : previous) : [...threads, entry];
    updateConversationList();
    if (view !== revision) return;
    if (edit) showConversationForm(false);
    else await openConversation(entry.id);
    if (workspace === selectedWorkspace) focusActiveConversation();
  } catch (error) {
    if (view === revision) status("conversation-status", error.message, true);
  } finally {
    submit.disabled = false;
  }
});
async function deleteConversation(entry, control) {
  const selectedWorkspace = workspace;
  const fromSidebar = conversationList.contains(control);
  if (!entry || entry.is_default || deletingConversations.has(entry.id)) return;
  if (!window.confirm(`Delete the “${entry.title}” conversation and its messages?`)) return;
  deletingConversations.add(entry.id);
  if (!fromSidebar) byId("conversation-menu").open = false;
  syncButtons();
  try {
    await api(path(selectedWorkspace, `conversations/${entry.id}`), { method: "DELETE" });
    if (workspace !== selectedWorkspace) return;
    threads = threads.filter((item) => item.id !== entry.id);
    if (activeThread === entry.id) await openConversation(threads[0].id);
    else updateConversationList();
    if (workspace === selectedWorkspace && activeSection === "ai-chat") {
      status("conversation-status", "Conversation deleted.");
      if (document.activeElement === document.body) {
        const sidebarVisible = !mobile.matches || layout.classList.contains("sources-open");
        const nextFocus = fromSidebar && sidebarVisible
          ? conversationList.querySelector('[aria-current="true"]')
          : byId("conversation-title");
        nextFocus?.focus({ preventScroll: true });
      }
    }
  } catch (error) {
    if (workspace === selectedWorkspace) {
      setSourcesOpen(true);
      status("conversation-status", error.message, true);
    }
  } finally {
    deletingConversations.delete(entry.id);
    syncButtons();
  }
}

byId("delete-conversation").addEventListener("click", (event) => {
  const entry = threads.find((item) => item.id === activeThread);
  void deleteConversation(entry, event.currentTarget);
});
add.addEventListener("click", selectFiles);
byId("attach-sources").addEventListener("click", selectFiles);
question.addEventListener("input", syncButtons);
question.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  if (!ask.disabled) question.form.requestSubmit();
});
byId("new-workspace").addEventListener("click", () => showWorkspaceForm(workspaceForm.hidden));
byId("cancel-workspace").addEventListener("click", () => {
  showWorkspaceForm(false);
  byId("new-workspace").focus();
});

byId("open-chat-settings").addEventListener("click", () => {
  window.addEventListener("hashchange", () => {
    searchSettings.open = true;
    searchSettings.querySelector("summary").focus();
  }, { once: true });
  window.location.hash = "ai-chat";
});
byId("refresh-settings").addEventListener("click", () => void refreshRuntimeSettings());

document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  setSourcesOpen(false);
  if (narrow.matches) setInspectorOpen(false);
  byId("main").focus();
});

navigation.addEventListener("click", (event) => {
  const link = event.target.closest("a[aria-current='page']");
  if (!link || link.hash !== window.location.hash || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  showSection(true);
});
window.addEventListener("hashchange", () => showSection(true));

workspaceForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = workspaceForm.querySelector("button[type=submit]");
  submit.disabled = true;
  try {
    const entry = await api("/workspaces", { method: "POST", data: { name: byId("workspace-name").value } });
    workspaces.push(entry);
    select.add(new Option(entry.name, entry.id));
    showWorkspaceForm(false);
    await openWorkspace(entry.id);
    select.focus();
  } catch (error) {
    status("workspace-selection-status", error.message, true);
  } finally {
    submit.disabled = false;
  }
});

picker.addEventListener("change", async () => {
  const id = workspace;
  const view = revision;
  const files = [...picker.files];
  picker.value = "";
  if (!files.length || !ready || uploads.has(id)) return;
  const useVision = byId("vision-upload").checked;
  byId("vision-upload").checked = false;
  uploads.add(id);
  syncButtons();
  const messages = [];
  let added = 0;
  let unchanged = 0;
  const report = (message, error = false) => {
    status("workspace-status", message, error);
    if (activeSection === "ai-chat") status("question-status", message, error);
  };
  try {
    for (const file of files) {
      if (view === revision) report(`Uploading ${file.name}…`);
      try {
        const visual = useVision && /\.(pdf|png|jpe?g)$/i.test(file.name);
        const result = await uploadHistory.upload(id, file, visual, (message) => {
          if (view === revision) report(message);
        });
        if (result.unchanged) unchanged += 1;
        else added += 1;
      } catch (error) {
        messages.push(`${file.name}: ${error.message}`);
      }
    }
    if (added) graphExplorer.invalidate(id);
    if (workspace !== id) return;
    const current = revision;
    const [documents, pins] = await Promise.all([
      api(path(id, "sources")), api(path(id, "saved-evidence")),
    ]);
    if (current !== revision) return;
    sources = documents;
    saved = pins;
    renderSources(id);
    renderSaved(id);
    if (!exchanges.length) renderConversation();
    const results = [added ? `Added ${added}.` : "", unchanged ? `${unchanged} already current.` : "", ...messages];
    report(results.filter(Boolean).join(" "), Boolean(messages.length));
  } catch (error) {
    if (workspace === id) report(error.message, true);
  } finally {
    uploads.delete(id);
    syncButtons();
  }
});

byId("question-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = question.value.trim();
  if (!text || ask.disabled) return;
  const id = workspace;
  const threadId = activeThread;
  const view = revision;
  const progress = "Preparing a reply…";
  searches.set(threadId, { text, status: progress });
  searchSettings.open = false;
  syncButtons();
  status("question-status", progress);
  renderConversation();
  thread.scrollTop = thread.scrollHeight;
  try {
    const result = await streamAnswer(path(id, "conversation"), {
        question: text, mode: mode.value, strategy: strategy.value,
        evidence_size: evidenceSize.value, answer_format: answerFormat.value,
        model: answerModel.value || "local", thread_id: threadId, auto_route: true,
    }, (event) => {
      if (view !== revision) return;
      const pending = byId("pending-question");
      if (!pending) return;
      if (event.type === "phase") {
        const message = {
          retrieving: "Searching your sources…",
          verifying: "Writing and checking the answer against your sources…",
          chatting: "Writing a reply…",
        }[event.phase] || progress;
        pending.querySelector(".answer-summary").textContent = message;
        status("question-status", message);
      }
      if (event.type === "claim") pending.querySelector(".answer").append(node("p", event.text));
    });
    searches.delete(threadId);
    if (view !== revision) {
      if (workspace === id && activeThread === threadId) await refresh(id, revision);
      return;
    }
    if (question.value.trim() === text) question.value = "";
    exchanges.push(result);
    if (!result.chat) inspectedExchange = result.id;
    renderConversation();
    renderInspector(id);
    if (!evidencePanel.hidden) inspectorBody.scrollTop = 0;
    if (!recapPanel.hidden) void loadRecap();
    thread.scrollTop = thread.scrollHeight;
    status("question-status", result.chat ? "" : result.generated?.status === "answered"
      ? "Cited answer added to the conversation."
      : result.evidence.length ? "Evidence added to the conversation." : "No supporting passages found.");
  } catch (error) {
    if (view === revision) status("question-status", error.message, true);
  } finally {
    searches.delete(threadId);
    if (workspace === id && activeThread === threadId && byId("pending-question")) renderConversation();
    syncButtons();
  }
});

const graphExplorer = createGraphExplorer(api, (prompt) => {
  window.addEventListener("hashchange", () => {
    if (!question.value.trim()) question.value = prompt;
    syncButtons();
    question.focus();
  }, { once: true });
  window.location.hash = "ai-chat";
});

const researchWorkspace = createResearchWorkspace(api);
const analysisWorkspace = createAnalysisWorkspace(api);
const uploadHistory = createUploadHistory(api, async (id) => {
  if (workspace === id) {
    await refresh(id, revision);
    graphExplorer.invalidate(id);
  }
});
renderNavigation(navigation);
showSection();
renderInspector("");
loadWorkspaces();
api("/retrieval").then((methods) => {
  strategy.replaceChildren(...Object.entries(methods).map(([id, label]) => new Option(label, id)));
  updateSearchLabel();
  researchWorkspace.strategies(methods);
}).catch(() => { /* The built-in keyword option remains available. */ });
api("/generation").then(({ available, local_available: local, models, openai }) => {
  const model = byId("model-status");
  model.textContent = local ? "Local model ready" : "Quoted evidence available";
  model.classList.toggle("evidence-only", !local);
  model.hidden = false;
  renderModelSettings({ local_available: local, models, openai });
  answerModel.replaceChildren(...Object.entries(models).map(([id, info]) =>
    new Option(info.label, id, id === "local", id === "local")
  ));
  researchWorkspace.models(models);
  byId("vision-upload-option").hidden = !openai.configured;
  answerFormat.hidden = !available;
  if (local) {
    answerFormat.querySelector('[value="generated"]').defaultSelected = true;
    answerFormat.value = "generated";
  }
}).catch(() => {
  byId("settings-model-status").textContent = "Could not check model availability.";
  byId("settings-hosted-status").textContent = "Could not check OpenAI availability.";
});
