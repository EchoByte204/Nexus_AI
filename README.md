# NEXUS AI

NEXUS AI is a local, single-user research workspace for documents, data, and source code. Upload sources, ask questions with citations, investigate relationships, and compare retrieval and answer quality. The app runs on your computer and opens without sign-in.

## Quick start on Windows

Open the project folder in VS Code and choose **Terminal → New Terminal**. Use a PowerShell terminal and run Nexus from the project root so it can find your workspace and model files.

### Run the existing setup

On this computer, the project folder is `D:\projects\NEXUS AI`.

```powershell
Set-Location 'D:\projects\NEXUS AI'
if (Test-Path '.nexus\python-libs') {
    $env:PYTHONPATH = (Resolve-Path '.nexus\python-libs').Path
}
python -m nexus.web
```

Open [NEXUS AI](http://127.0.0.1:8765/). Leave the terminal running and press **Ctrl+C** there to stop the app.

### Set up a fresh copy

Use Python 3.11 or 3.12. From the project root, create a virtual environment and install the pinned dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m nexus.web
```

The base setup supports keyword search and quoted evidence without an API key, Docker, or downloaded models.

## Models and search setup

### Local answers with Qwen

On Windows x64, open a second PowerShell terminal in the project root and start the llama.cpp launcher.

```powershell
pwsh -File .\scripts\local-generation.ps1
```

The first run downloads and verifies the CPU runtime and the approximately 491 MB Qwen2.5 0.5B Instruct model. Keep the model terminal running. It listens on `127.0.0.1:8766`. Refresh Nexus and check **Settings** for model readiness. When the model is ready, **Grounded answer** uses it by default.

### Semantic, hybrid, and adaptive search

Stop the web app before adding local English embeddings and reranking to the virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-semantic.txt
.\.venv\Scripts\python.exe -m nexus.semantic --download --with-reranker
.\.venv\Scripts\python.exe -m nexus.web
```

Use **AI Chat → Search settings → Retrieval method** to choose a strategy. BGE Small embeds passages on the CPU. Nexus builds and caches vectors when a strategy first needs them for the current source versions.

| Method | How it searches |
| --- | --- |
| Keyword (BM25) | Matches terms in source passages. Available by default. |
| Semantic | Matches passages by embedding similarity. |
| Hybrid | Combines keyword and semantic rankings. |
| Reranked hybrid | Applies a local MiniLM cross-encoder to hybrid results. |
| Adaptive | Can run one rewritten search when initial evidence is weak. **Evidence → Search activity** shows whether it retried. |

### Optional OpenAI GPT-6.2 Sol

To enable Sol, set `OPENAI_API_KEY` in the same PowerShell terminal that starts Nexus. The prompt masks the key and keeps it out of the command you type.

```powershell
$nexusKey = Read-Host 'OpenAI API key' -AsSecureString
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', $nexusKey).Password
Remove-Variable nexusKey
```

Start or restart Nexus from that terminal. In **AI Chat → Search settings → Answer model**, choose **OpenAI GPT-6.2 Sol**. Deep Research and the answer benchmark have their own model selectors.

When you select OpenAI, grounded answers and research send the question and selected passages. General chat sends the question and recent general chat turns from the active conversation. Visual extraction sends the selected image or rendered PDF pages. The answer benchmark uses fictional evidence. Local retrieval and local inference run on your computer.

## Workspaces

| Workspace | What you can do |
| --- | --- |
| **Knowledge Base** | Add sources, inspect indexing status, cancel uploads, retry eligible failures, and download source versions. |
| **AI Chat** | Chat with Nexus, ask questions about sources, follow up in a thread, compare sources, and reopen citations. |
| **Deep Research** | Queue a multi-pass research run, review cited findings and potential disagreements, and download the report as Markdown. |
| **Knowledge Graph** | Search entities and documents, follow connections on the map, and open the passage behind a connection. |
| **Data Analysis** | Chat with a selected CSV or JSON dataset, inspect computed results and charts, draft Python, or inspect source code. |
| **Agent Monitor** | View research stages, search timings, model token usage, and run status. |
| **Evaluation Lab** | Compare retrieval and answer quality on fixed fictional datasets and export JSON results. |

Start in **Overview** to see counts for the selected workspace, download recent source versions, and open any of the seven tools. Use the sidebar to switch workspaces or conversations. On a narrow screen, open the sidebar from the top bar.

### Upload and index sources

1. In **Knowledge Base**, select **Add sources**. Nexus accepts TXT, Markdown, searchable PDF, Word (`.docx`), PowerPoint (`.pptx`), HTML, CSV, JSON, Python, JavaScript, TypeScript, and SQL. Each file can be up to 12 MiB.
2. Open **Upload history** to see queued, running, and finished uploads. Eligible failures offer **Retry**.
3. To index a PNG, JPEG, or scanned PDF, select **Use OpenAI visual extraction** before uploading. This path requires Sol and accepts PDFs of up to four pages. PDF rendering requires `pdftoppm` from Poppler on your PATH. Visual citations include a page or region label and identify the text as AI extraction.

Uploading changed content under the same filename creates a new source version. Citations identify a version and a line, paragraph, slide, page, or visual region. Deleting a source removes access to its citations and saved passages.

### Ask and inspect an answer

Use **AI Chat** for both general questions and document questions. Try “Hi,” “What is photosynthesis?” or “What does my document say about guest accounts?” Nexus uses recent turns in the active conversation for general follow-ups. General model replies are labeled **General answer**. Start the local model for generated general replies, or pick a configured OpenAI model in **Search settings**.

1. To ask about a specific source, mention your document or filename. Choose **Grounded answer** or **Quoted evidence** to control how Nexus presents source results.
2. Open **Search settings** to choose a retrieval method, adjust **Evidence size**, or select **Compare sources**.
3. Select a citation such as **E1**, or select **View evidence**. The **Details** panel shows the original passage, its location and version, and the evidence budget. Use it to save a passage with a note or open the conversation recap.

Nexus streams progress and verified claims. If a generated answer has insufficient support, Nexus surfaces any retrieved source excerpts. When search misses, try a specific question about the document or change the retrieval method.

Use **+** beside **Conversations** to create a thread. The title menu lets you rename it. The trash button beside a named thread deletes that conversation and its messages after confirmation. The main conversation is protected.

### Run research and inspect execution

Enter a question in **Deep Research**, then choose **Analytical** or **Deep research**, the model, and the retrieval strategy. Nexus saves the run and evidence as it progresses through planning, retrieval, analysis, verification, and report writing. **Agent Monitor** shows the stages, and active runs can be cancelled.

Review the cited passages before relying on a finding. Nexus flags a potential disagreement when matching statements in different sources give different values. Download a finished report as Markdown. To remove a finished run, select **Delete** beside it in **Research runs** and confirm. This removes the saved report and its trace from Agent Monitor and keeps the original source files.

### Explore the graph or analyze a file

The **Knowledge Graph** indexes existing sources the first time you open it and follows their latest versions. It uses headings, named mentions, and supported English relationship patterns. Select a node to see its connections, then choose **Evidence** to open the supporting passage. **Ask AI Chat** drafts a question about the selected node.

In **Data Analysis**, select a CSV or JSON source above the conversation. Open **Profile and preview** to inspect its columns and sample rows. Ask questions such as “What values are missing?”, “Average sales by region,” or “Correlation between sales and cost” using the dataset’s column names. Built-in calculations run across the full dataset without a model or Docker and show the methods, records used, tables, and charts where applicable. Use a follow-up such as “And the total?” after a grouped answer. Chats are separate for each source version and stay in the current browser session until the page reloads.

For a custom calculation, enter the task and select **Draft Python**. Review the draft in the editor and select **Run Python** when the sandbox is configured. Local Qwen is the default for drafts. If you choose OpenAI in **Python draft options**, the explicit draft request sends your question, the previous question, and the dataset schema. Nexus reads the dataset rows locally.

Open Python, JavaScript, TypeScript, or SQL files to inspect their contents. Python files can also show extracted symbols. Dataset analysis accepts files up to 4 MiB with up to 10,000 records and 100 columns.

**Isolated Python** requires a working local Docker engine and a trusted, preinstalled image specified by digest in `NEXUS_PYTHON_IMAGE`. Run `docker version` to check that the engine responds, then start Nexus from the terminal that has the image setting. The sandbox provides the selected dataset as `rows` and `columns`. It runs without network access, with a 2 MiB serialized input limit and a 10-second execution limit. Engine-backed acceptance testing is pending.

### Evaluate retrieval and answers

Open [Evaluation Lab](http://127.0.0.1:8765/evaluation). Choose the **Development set** (18 questions) or **Validation set** (16 questions), then select **Run benchmark**. Inspect a method, filter to **Misses and gaps**, or download a JSON comparison.

Expand **Answer quality benchmark** to compare available answer models on six fixed cases, including abstention and instruction-like text in a source. Both benchmarks use fictional passages. Sol runs count toward the app's hosted-model budget. See the [evaluation strategy](docs/architecture/evaluation-strategy.md) for metrics and limitations.

## Capacity and performance

Nexus can store up to **100 sources in one workspace**. A workspace can fill sooner if its files produce 3,000 searchable passages or the retained file versions reach 64 MiB. Nexus keeps past versions of originals, and search indexes the latest version of each source.

| Limit | Current local build |
| --- | --- |
| Sources per workspace | 100 distinct filenames |
| Searchable passages per workspace | 3,000 across the latest source versions |
| Original file storage per workspace | 64 MiB across all retained versions. The SQLite file can be larger because it also holds indexes, conversations, and job data. |
| Individual upload | 12 MiB. Text extraction allows up to 600,000 characters per document. |
| Searchable PDF and PowerPoint | Up to 250 pages per PDF or 250 slides per PowerPoint |
| PDF with OpenAI visual extraction | Up to 4 pages |
| Background upload queue per workspace | Up to 12 queued or running files and 64 MiB of staged payloads, including retained failed uploads |
| Dataset profiling | Up to 4 MiB, 10,000 records, and 100 columns |

### Measured on one local machine

Tested on Windows with an Intel Core i7-12700H, 15.6 GiB of usable RAM, and Python 3.11.9. The benchmark submitted batches of 10 synthetic TXT files through the background upload API and ran 30 sequential keyword searches at each size. Each file produced 30 searchable passages. Ingestion time is cumulative and includes parsing, passage and graph indexing, and waiting for the upload jobs to finish. Search timings cover the in-process API call, including saving the exchange to SQLite.

| Files indexed | Searchable passages | Ingestion time | Keyword search median | Keyword search p95 |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 300 | 0.42 s | 34 ms | 67 ms |
| 50 | 1,500 | 3.49 s | 159 ms | 187 ms |
| 100 | 3,000 | 6.95 s | 385 ms | 467 ms |

In a keyword-only repeat, the 100-file corpus indexed in 4.74 seconds and keyword searches took 137 ms median and 156 ms p95. Local timings varied between the two runs.

At 100 files, the corpus was 1.89 MiB. The first hybrid search took **176.2 seconds** to build the embeddings and retrieve evidence. After caching, hybrid search took **160 ms median** and **188 ms p95** over 30 searches. Keyword search found the target passage for **30 of 30** exact-identifier questions at this size. Hybrid found it for **29 of 30**.

The boundary checks accepted a 12 MiB HTML file and 64 MiB of originals across six versions in a separate workspace. Nexus rejected an upload one byte over 12 MiB, excess extracted text, a 3,001st searchable passage, a 101st source, and another version after reaching 64 MiB. The timing run used a single client and synthetic plain text. Large PDFs, scanned documents, and concurrent workloads still need separate performance tests.

### Retrieval and answer quality

The Evaluation Lab validation set has 16 fictional questions, including four with no supporting passage. Recall@3 measures how much of the labeled evidence appears in the first three results.

| Retrieval method | Recall@3 | Correct abstentions |
| --- | ---: | ---: |
| Keyword (BM25) | 66.7% | 2 of 4 |
| Semantic | 75.0% | 4 of 4 |
| Hybrid | 83.3% | 2 of 4 |
| Reranked hybrid | 75.0% | 3 of 4 |
| Adaptive | 75.0% | 3 of 4 |

The local **Qwen2.5 0.5B Instruct** model passed **4 of 6** fixed-evidence answer cases at a median of **1.45 seconds** per case. It failed the comparison and false-premise cases. Both quality benchmarks use small synthetic fixtures, so the scores apply to those cases.

### Reproduce the capacity test

Run this from the project root with the local embedding and reranking assets downloaded. Start the local Qwen model to include the answer-quality results. See [semantic search setup](#semantic-hybrid-and-adaptive-search).

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-semantic.txt
.\.venv\Scripts\python.exe -m scripts.evaluate_capacity --hybrid --quality
```

The [benchmark script](scripts/evaluate_capacity.py) creates a temporary database, uses synthetic files, and prints JSON results. It runs locally without OpenAI. For a keyword-only capacity test, install the development requirements and run the script without flags.

## Configuration and data

Open **Settings** to check local model readiness, hosted budget usage, available retrieval methods, Python sandbox configuration, and workspace limits. **Refresh status** rechecks the running server.

Set these values in the server terminal or the environment of the process that starts Nexus. [The example environment file](.env.example) lists the settings. PowerShell or your service manager must pass the values to Nexus.

| Setting | Purpose |
| --- | --- |
| `NEXUS_DB` | SQLite file path. Defaults to `.nexus/nexus.sqlite3` relative to the project root. |
| `OPENAI_API_KEY` | Enables Sol when the app budget is positive. Keep the value in the server environment. |
| `NEXUS_OPENAI_BUDGET_USD` | Cumulative cap for hosted model use tracked in this Nexus database. Defaults to USD 5. Set it to `0` to disable hosted inference. |
| `NEXUS_PYTHON_IMAGE` | Digest-pinned Docker image for optional Python execution. |

The database holds workspace data, versioned files, conversation history, and durable jobs. Local model assets are stored under `.nexus`. Stop Nexus before copying the database for backup. The app listens on loopback for use on a trusted personal computer. See [Security](SECURITY.md) for workspace data and disclosure guidance.

### Implemented MCP tools

Nexus runs a separate, optional MCP server over local `stdio`. A trusted MCP client launches it for one workspace. Install the optional dependencies and use the workspace ID from the [local workspaces endpoint](http://127.0.0.1:8765/api/workspaces).

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
.\.venv\Scripts\python.exe -m nexus.mcp_server --workspace WORKSPACE_ID
```

| Tool | What it returns |
| --- | --- |
| `list_sources` | Files and their current versions in the selected workspace. |
| `search_passages` | Up to six keyword matches with exact excerpts and source locations. |
| `hybrid_search` | Up to three matches ranked using keyword and local vector search. Requires the local embedding assets. |
| `read_passage` | Full text and provenance for one passage ID. |
| `retrieve_chunks` | Full text and provenance for up to six passage IDs. |
| `search_graph` | Entities and documents matching a graph query. |
| `read_connections` | The first page of relationships for a graph node. |

The optional `nexus.mcp_gateway` command discovers and calls approved read-only tools from configured stdio connectors. The Nexus web app uses its Python services directly. External providers such as GitHub and web search, along with automatic agent routing, remain on the roadmap. See the setup example and proposed tools in the [MCP integration guide](docs/architecture/mcp-tools.md).

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Port 8765 is already in use | Open [Nexus](http://127.0.0.1:8765/) to check whether it is already running. To launch your own instance, stop the existing one first. |
| Local model is offline | Start `scripts/local-generation.ps1` from a second terminal and refresh Nexus. |
| Semantic or adaptive search is missing | Install the optional requirements and download the model assets, then restart Nexus. |
| Sol is missing | Check that the server terminal has `OPENAI_API_KEY` and a positive `NEXUS_OPENAI_BUDGET_USD`, then restart Nexus. |
| A scanned PDF yields no searchable text | Enable visual extraction before upload. Check the four-page limit and confirm `pdftoppm` is on PATH. |
| Run Python is disabled | Check the Docker engine and `NEXUS_PYTHON_IMAGE` in the server environment, then restart Nexus. |
| The app opens an empty workspace | Check the selected workspace, project working directory, and `NEXUS_DB` path before uploading again. |

## Development and verification

The current implementation uses FastAPI, SQLite, a JavaScript browser UI, local inference adapters, and durable background workers. See the [architecture overview](docs/architecture/overview.md) and [architecture decisions](docs/adr/README.md) for component boundaries.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check nexus tests
Invoke-RestMethod 'http://127.0.0.1:8765/api/health'
```

The latest local audit passed 28 regression tests, checked all seven workspaces in Edge, and exercised all seven MCP tools over stdio. Install `requirements-mcp.txt` in the development environment to include the two MCP integration tests. The [verification log](harness/build-log.md) records the results and remaining checks. The [GitHub Actions workflow](.github/workflows/verify.yml) defines the default CI checks.

All seven workspaces are available in the local build. Shared accounts and roles, PostgreSQL and Redis infrastructure, production deployment, parallel specialist execution, and broader evaluations are still planned. See the [roadmap](PLANS.md), [product requirements](docs/requirements/product.md), and [engineering rules](AGENTS.md).
