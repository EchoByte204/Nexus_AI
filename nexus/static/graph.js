const byId = (id) => document.getElementById(id);
const predicates = {
  mentions: "mentions",
  supplied: "supplied",
  manufactured: "manufactured",
  developed: "developed",
  authored: "authored",
  founded: "founded",
  approved: "approved",
  leads: "leads",
  operates: "operates",
  uses: "uses",
  depends_on: "depends on",
  works_for: "works for",
  part_of: "is part of",
  based_in: "is based in",
};

function element(tag, text = "", className = "") {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function svgElement(tag, attributes = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

function button(text, className, click) {
  const control = element("button", text, className);
  control.type = "button";
  control.addEventListener("click", click);
  return control;
}

function setStatus(id, message = "", error = false) {
  const status = byId(id);
  status.textContent = message;
  status.classList.toggle("error", error);
}

function setPages(id, page, load) {
  const controls = byId(id);
  const previous = controls.querySelector('[data-page="previous"]');
  const next = controls.querySelector('[data-page="next"]');
  previous.disabled = page?.previous_offset == null;
  next.disabled = page?.next_offset == null;
  previous.onclick = previous.disabled ? null : () => load(page.previous_offset);
  next.onclick = next.disabled ? null : () => load(page.next_offset);
  controls.hidden = previous.disabled && next.disabled;
}

function kindLabel(kind) {
  return kind === "document" ? "Document" : "Entity";
}

function relationNames(selected, connection) {
  const outgoing = connection.left_id === selected.id;
  return outgoing ? [selected.label, connection.label] : [connection.label, selected.label];
}

function makeMap(selected, connections, visit) {
  const distinct = new Map();
  for (const edge of connections) {
    if (!distinct.has(edge.id)) distinct.set(edge.id, edge);
    if (distinct.size === 6) break;
  }
  const neighbors = [...distinct.values()];
  const compact = byId("graph-map").clientWidth < 470;
  const size = compact ? { width: 360, height: 260, x: 115, y: 91, card: 54, letters: 14 }
    : { width: 640, height: 310, x: 228, y: 102, card: 77, letters: 20 };
  const svg = svgElement("svg", {
    viewBox: ["0", "0", size.width, size.height].join(" "), role: "group", "aria-label": "Connection map",
  });
  const definitions = svgElement("defs");
  const marker = svgElement("marker", {
    id: "graph-arrow", viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 6, markerHeight: 6, orient: "auto",
  });
  marker.append(svgElement("path", { d: "M0 0 L8 4 L0 8 Z", class: "map-arrow" }));
  definitions.append(marker);
  svg.append(definitions);

  function card(item, x, y, current) {
    const group = svgElement("g", { class: current ? "map-node map-selected" : "map-node map-" + item.kind });
    const title = svgElement("title");
    title.textContent = item.label;
    const label = svgElement("text", { x, y, "text-anchor": "middle", "dominant-baseline": "central" });
    const characters = Array.from(item.label);
    label.textContent = characters.length > size.letters ? characters.slice(0, size.letters - 2).join("") + "…" : item.label;
    group.append(title, svgElement("rect", { x: x - size.card, y: y - 23, width: size.card * 2, height: 46, rx: 11 }), label);
    if (current) return group;
    const link = svgElement("a", { href: "#knowledge-graph", "aria-label": "Explore " + item.label });
    link.addEventListener("click", (event) => {
      event.preventDefault();
      visit(item.id, 0, true);
    });
    link.append(group);
    return link;
  }

  const cards = [];
  const center = { x: size.width / 2, y: size.height / 2 };
  neighbors.forEach((item, index) => {
    const angle = index * Math.PI * 2 / Math.max(2, neighbors.length);
    const dx = size.x * Math.cos(angle);
    const dy = size.y * Math.sin(angle);
    const distance = Math.min(size.card / Math.abs(dx), 23 / Math.abs(dy));
    const near = { x: center.x + distance * dx, y: center.y + distance * dy };
    const far = { x: center.x + (1 - distance) * dx, y: center.y + (1 - distance) * dy };
    const from = item.left_id === selected.id ? near : far;
    const to = item.left_id === selected.id ? far : near;
    const relation = item.predicate === "mentions" ? { class: "map-mention" } : { "marker-end": "url(#graph-arrow)" };
    svg.append(svgElement("line", { x1: from.x, y1: from.y, x2: to.x, y2: to.y, ...relation }));
    cards.push(card(item, center.x + dx, center.y + dy, false));
  });
  svg.append(card(selected, center.x, center.y, true), ...cards);
  return svg;
}

export function createGraphExplorer(api, askChat) {
  const query = byId("graph-query");
  const kind = byId("graph-kind");
  const list = byId("graph-nodes");
  const details = byId("graph-details");
  const evidencePanel = byId("graph-evidence");
  let workspace = "";
  let selected = null;
  let searchRequest;
  let nodeRequest;
  let evidenceRequest;
  let evidenceOrigin;

  function path(resource = "") {
    return "/workspaces/" + encodeURIComponent(workspace) + "/graph" + resource;
  }

  function clearEvidence(restoreFocus = false) {
    evidenceRequest?.abort();
    evidencePanel.hidden = true;
    byId("graph-evidence-list").replaceChildren();
    setPages("graph-evidence-pages");
    if (restoreFocus && evidenceOrigin?.isConnected) evidenceOrigin.focus();
    evidenceOrigin = null;
  }

  function showSelected() {
    for (const control of list.querySelectorAll("button[data-node]")) {
      if (control.dataset.node === selected?.id) control.setAttribute("aria-current", "true");
      else control.removeAttribute("aria-current");
    }
  }

  function passageCard(entry) {
    const article = element("article", "", "graph-passage");
    const source = element("strong", entry.source);
    const location = element("p", [entry.location, "Version " + entry.version].join(" · "), "graph-kind");
    const quote = element("blockquote", entry.quote);
    const actions = element("div", "", "graph-passage-actions");
    const download = element("a", "Download version " + entry.version, "text-action");
    const home = "/workspaces/" + encodeURIComponent(workspace);
    download.href = "/api" + home + "/sources/" + encodeURIComponent(entry.source_id) + "/versions/" + entry.version;
    const passage = element("details", "", "graph-full-passage");
    const expand = element("summary", "Show full passage", "text-action");
    const text = element("p", "", "graph-passage-text");
    passage.append(expand, text);
    passage.addEventListener("toggle", async () => {
      if (!passage.open || text.textContent || !passage.isConnected) return;
      text.textContent = "Loading passage…";
      try {
        const result = await api(home + "/evidence/" + encodeURIComponent(entry.chunk_id));
        text.textContent = result.body;
      } catch (error) {
        text.replaceChildren(element("span", error.message, "error"));
      }
    });
    actions.append(passage, download);
    article.append(source, location, quote, actions);
    return article;
  }

  async function loadEvidence(node, connection, offset = 0, origin) {
    evidenceRequest?.abort();
    const request = new AbortController();
    evidenceRequest = request;
    evidenceOrigin = origin || evidenceOrigin;
    const [left, right] = relationNames(node, connection);
    const heading = byId("graph-evidence-title");
    heading.textContent = left + " " + predicates[connection.predicate] + " " + right;
    evidencePanel.hidden = false;
    byId("graph-evidence-list").replaceChildren();
    setPages("graph-evidence-pages");
    setStatus("graph-evidence-status", "Loading supporting passages…");
    if (origin) heading.focus();
    const parameters = new URLSearchParams({
      left: connection.left_id, predicate: connection.predicate, right: connection.right_id, offset,
    });
    try {
      const result = await api(path("/evidence?" + parameters), { signal: request.signal });
      if (request.signal.aborted) return;
      byId("graph-evidence-list").replaceChildren(...result.evidence.map(passageCard));
      setStatus("graph-evidence-status", result.evidence.length ? "" : "No supporting passages on this page.");
      setPages("graph-evidence-pages", result, (page) => void loadEvidence(node, connection, page));
      if (!origin) heading.focus();
    } catch (error) {
      if (!request.signal.aborted) setStatus("graph-evidence-status", error.message, true);
    }
  }

  function connectionRow(node, connection) {
    const item = element("li");
    const label = element("div", "", "graph-relationship");
    const neighbor = button(connection.label, "graph-entity-link", () => void loadNode(connection.id, 0, true));
    const relation = element("span", predicates[connection.predicate], "graph-relation");
    const anchor = element("span", node.label);
    const arrow = () => element("span", "→", "graph-direction");
    if (connection.left_id === node.id) label.append(anchor, arrow(), relation, arrow(), neighbor);
    else label.append(neighbor, arrow(), relation, arrow(), anchor);
    const support = button("Evidence (" + connection.support + ")", "button", (event) => {
      void loadEvidence(node, connection, 0, event.currentTarget);
    });
    item.append(label, support);
    return item;
  }

  async function loadNode(id, offset = 0, focus = false) {
    nodeRequest?.abort();
    const request = new AbortController();
    nodeRequest = request;
    clearEvidence();
    setStatus("graph-connections-status", "Loading connections…");
    try {
      const result = await api(path("/" + encodeURIComponent(id) + "?offset=" + offset), { signal: request.signal });
      if (request.signal.aborted) return null;
      clearEvidence();
      selected = result.node;
      details.hidden = false;
      byId("graph-selection-kind").textContent = kindLabel(selected.kind);
      byId("graph-selection").textContent = selected.label;
      byId("graph-map").replaceChildren();
      if (result.connections.length) byId("graph-map").append(makeMap(selected, result.connections, loadNode));
      byId("graph-connections").replaceChildren(...result.connections.map((edge) => connectionRow(selected, edge)));
      setPages("graph-connection-pages", result, (page) => void loadNode(id, page, true));
      setStatus("graph-connections-status", result.connections.length ? "" : "No connections were extracted for this node.");
      showSelected();
      if (focus) byId("graph-selection").focus();
      return true;
    } catch (error) {
      if (request.signal.aborted) return null;
      details.hidden = true;
      selected = null;
      showSelected();
      setStatus("graph-status", error.message, true);
      return false;
    }
  }

  async function browse(offset = 0, preserve = false) {
    searchRequest?.abort();
    const request = new AbortController();
    searchRequest = request;
    if (!workspace) return;
    const parameters = new URLSearchParams({ q: query.value.trim(), kind: kind.value, offset });
    setStatus("graph-status", "Loading graph…");
    try {
      const result = await api(path("?" + parameters), { signal: request.signal });
      if (request.signal.aborted) return;
      list.replaceChildren(...result.nodes.map((node) => {
        const row = element("li");
        const control = button("", "graph-node-button", () => void loadNode(node.id, 0, true));
        control.dataset.node = node.id;
        control.append(element("strong", node.label), element("span", kindLabel(node.kind), "graph-kind"));
        row.append(control);
        return row;
      }));
      setPages("graph-node-pages", result, (page) => void browse(page));
      const first = result.nodes[0];
      if (!first) {
        nodeRequest?.abort();
        clearEvidence();
        selected = null;
        details.hidden = true;
        setStatus("graph-status", query.value.trim() || kind.value !== "all"
          ? "No matching nodes." : "Add documents in Knowledge Base to build your graph.");
        return;
      }
      showSelected();
      setStatus("graph-status");
      const target = preserve && selected ? selected.id : first.id;
      const loaded = await loadNode(target);
      if (loaded === false && !request.signal.aborted && target !== first.id) {
        setStatus("graph-status");
        await loadNode(first.id);
      }
    } catch (error) {
      if (!request.signal.aborted) setStatus("graph-status", error.message, true);
    }
  }

  byId("graph-search").addEventListener("submit", (event) => {
    event.preventDefault();
    void browse();
  });
  kind.addEventListener("change", () => void browse());
  byId("close-graph-evidence").addEventListener("click", () => clearEvidence(true));
  byId("graph-ask").addEventListener("click", () => {
    if (selected) askChat("What do my sources say about " + selected.label + "?");
  });

  return {
    invalidate(id) {
      if (id !== workspace) return;
      selected = null;
      searchRequest?.abort();
      nodeRequest?.abort();
      clearEvidence();
      details.hidden = true;
      if (!byId("knowledge-graph-view").hidden) void browse();
    },
    open(id) {
      if (id !== workspace) {
        searchRequest?.abort();
        nodeRequest?.abort();
        clearEvidence();
        workspace = id;
        selected = null;
        query.value = "";
        kind.value = "all";
        details.hidden = true;
        list.replaceChildren();
        setPages("graph-node-pages");
      }
      if (workspace) void browse(0, true);
      else setStatus("graph-status", "Opening workspace…");
    },
  };
}
