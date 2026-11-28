const svgNamespace = "http://www.w3.org/2000/svg";
const sections = [
  ["overview", "Overview"],
  ["knowledge-base", "Knowledge Base"],
  ["ai-chat", "AI Chat"],
  ["deep-research", "Deep Research"],
  ["knowledge-graph", "Knowledge Graph"],
  ["data-analysis", "Data Analysis"],
  ["agent-monitor", "Agent Monitor"],
  ["evaluation", "Evaluation Lab"],
  ["settings", "Settings"],
];

export function renderNavigation(nav) {
  for (const [id, title] of sections) {
    const link = document.createElement("a");
    link.href = id === "evaluation" ? "/evaluation" : `/#${id}`;
    link.dataset.section = id;
    const icon = document.createElementNS(svgNamespace, "svg");
    const glyph = document.createElementNS(svgNamespace, "use");
    icon.classList.add("icon");
    icon.setAttribute("aria-hidden", "true");
    glyph.setAttribute("href", `/static/workspace-icons.svg#${id}`);
    icon.append(glyph);
    link.append(icon, title);
    nav.append(link);
  }
}

export function currentSection() {
  if (window.location.pathname === "/evaluation") return "evaluation";
  const id = window.location.hash.slice(1);
  return sections.some(([section]) => section === id && section !== "evaluation") ? id : "ai-chat";
}

export function markCurrentSection(nav, id) {
  for (const link of nav.querySelectorAll("a")) {
    if (link.dataset.section === id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  return nav.querySelector('[aria-current="page"]');
}
