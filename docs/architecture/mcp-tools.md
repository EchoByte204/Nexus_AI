# MCP integration

Nexus exposes workspace-scoped tools through its local MCP server. Its separate MCP gateway can discover and call explicitly configured read-only stdio tools. Run the gateway independently when you need it. AI Chat, Deep Research, uploads, and Data Analysis continue to call their current Python services.

## Available today

The Nexus server exposes `list_sources`, `search_passages`, `read_passage`, `search_graph`, and `read_connections`. The two new tools are `hybrid_search`, which combines keyword and local vector retrieval, and `retrieve_chunks`, which returns the full text and provenance of up to six passages. Every call is scoped to the configured workspace. Hybrid search needs the local embedding model. It reuses stored vectors where available and computes missing vectors for the request.

The gateway starts only the local executable selected in its configuration. It filters discovered tools against the configured allowlist and each tool's read-only annotation. Calls use a deadline, bounded arguments, and an output limit. Gateway audit entries go to stderr and report the connector, tool, outcome, and duration. Tool arguments, results, and credentials stay out of those entries. Configure a trusted executable with narrowly scoped credentials. Server annotations are self-reported, and the process has the privileges of its operating-system account.

## Proposed tool catalog

| Server | Proposed tool names | Purpose and status |
| --- | --- | --- |
| Nexus RAG | `hybrid_search`, `retrieve_chunks` | Implemented for uploaded sources and provenance. Current workspace limits are in the README. |
| Filesystem | `read_file`, `list_directory` | Read files and list directories under explicitly authorized roots. Candidate. |
| GitHub | `search_code`, `get_file` | Search and read authorized repositories. Candidate with repository-scoped read access. |
| Web Search | `search_web`, `fetch_page` | Find and retrieve external references. Candidate with explicit outbound access. |
| Academic Research | `search_papers`, `get_paper` | Find research papers and preserve identifiers and provenance. Candidate. |
| Browser | `navigate`, `extract_content` | Read approved sites from a dedicated browser profile. Candidate. |
| PostgreSQL | `query_database`, `list_tables` | Analyze structured data through a read-only database role. Candidate. |
| Python Sandbox | `execute_python`, `analyze_dataset` | Run bounded calculations. Nexus has a local analysis workspace and a separate Docker execution path. MCP exposure is proposed. |
| Neo4j | `query_graph`, `find_relationships` | Query an authorized graph database. Candidate. Nexus has separate local graph tools. |
| Memory | `search_memory`, `save_memory` | Retrieve and persist research context. Proposed workspace-scoped tools. Saving requires a separate write policy. |
| Document Intelligence | `extract_tables`, `extract_figures` | Extract structured document evidence. MCP exposure is proposed. |
| Visualization | `generate_chart`, `plot_data` | Produce figures from approved data. MCP exposure is proposed. |
| Report Generation | `generate_pdf`, `generate_docx` | Export findings as documents. Proposed. The current report export is Markdown. |
| Verification | `verify_citation`, `check_grounding` | Check provenance and support for claims. MCP exposure is proposed. |
| Evaluation | `evaluate_retrieval`, `evaluate_response` | Measure search and answer quality. MCP exposure is proposed. |

These names describe the proposed Nexus-facing interface. Match names and argument schemas against the selected provider before implementing an adapter.

## Candidate providers

| Provider | Proposed use | Upstream project |
| --- | --- | --- |
| Filesystem | Inspect files in an approved directory | [MCP Filesystem](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem) |
| GitHub | Read repository contents and search code | [GitHub MCP Server](https://github.com/github/github-mcp-server) |
| Git | Inspect repository history | [MCP Git](https://github.com/modelcontextprotocol/servers/tree/main/src/git) |
| Playwright | Extract information from websites | [Playwright MCP](https://github.com/microsoft/playwright-mcp) |
| Fetch | Retrieve page content | [MCP Fetch](https://github.com/modelcontextprotocol/servers/tree/main/src/fetch) |
| Brave Search | Find web sources | [Brave Search MCP](https://github.com/brave/brave-search-mcp-server) |
| Memory | Explore a persistent knowledge graph | [MCP Memory](https://github.com/modelcontextprotocol/servers/tree/main/src/memory) |
| Sequential Thinking | Explore structured planning | [MCP Sequential Thinking](https://github.com/modelcontextprotocol/servers/tree/main/src/sequentialthinking) |

The reference servers are educational examples. Provider rollout needs a review of authenticated scopes, data handling, host access, side effects, and tool schemas. Several candidates expose capabilities beyond read-only access. [MCP reference server guidance](https://github.com/modelcontextprotocol/servers#model-context-protocol-reference-servers)

## Proposed agent routing

The supervisor plans the task and assigns a specialist. The gateway checks the specialist's tool permissions and execution budget before calling the selected connector. Responses enter the evidence path as data. Agent Monitor can record the connector and outcome once agent routing is connected.

| Specialist | Proposed tools |
| --- | --- |
| Research | Web search, arXiv or another academic provider, browser |
| Retrieval | Hybrid RAG, Knowledge Graph, approved filesystem reads |
| Coding | GitHub, Git history, isolated Python |
| Analysis | Read-only PostgreSQL, isolated Python, visualization |
| Verification | Citation checking, evidence retrieval, evaluation |
| Writer | PDF, DOCX, and research-report generation |

Start from read-only discovery and explicitly selected calls. Agent-triggered external research needs an opt-in control and citation provenance for external results. Persistent memory, generated files, and other writes depend on a separate approval and scoping path.

## Try the gateway locally

With the Nexus Python environment and MCP requirements installed, create a local gateway file for the workspace you want to expose. The example uses the first workspace returned by the running app.

```powershell
$nexusWorkspace = (Invoke-RestMethod 'http://127.0.0.1:8765/api/workspaces' | Select-Object -First 1).id
$nexusEnvironment = @()
if (Test-Path '.venv\Scripts\python.exe') {
    $nexusPython = (Resolve-Path '.venv\Scripts\python.exe').Path
} else {
    $nexusPython = (& python -c 'import sys; print(sys.executable)').Trim()
    if (Test-Path '.nexus\python-libs') {
        $env:PYTHONPATH = (Resolve-Path '.nexus\python-libs').Path
        $nexusEnvironment = @('PYTHONPATH')
    }
}
$nexusGateway = @{
    connectors = @{
        nexus = @{
            command = $nexusPython
            cwd = (Get-Location).Path
            args = @('-m', 'nexus.mcp_server', '--workspace', $nexusWorkspace)
            allow_tools = @('list_sources', 'search_passages', 'retrieve_chunks')
            env_names = $nexusEnvironment
        }
    }
}
$nexusGateway | ConvertTo-Json -Depth 6 | Set-Content '.nexus\mcp-gateway.json' -Encoding utf8
& $nexusPython -m nexus.mcp_gateway --config '.nexus\mcp-gateway.json' --server nexus list
'{"query":"What do my documents say about the project?"}' |
    & $nexusPython -m nexus.mcp_gateway --config '.nexus\mcp-gateway.json' --server nexus call search_passages
```

The example assumes the default Nexus database. For a server using `NEXUS_DB`, pass its path with `--database` in the connector arguments. A connector that needs credentials can list the environment variable names it uses in `env_names`. Set the values in the process environment. If you allow `hybrid_search` and expect cold embedding builds, set the connector's `timeout_seconds` to suit the workspace. It defaults to 20 seconds and accepts up to 240 seconds.
