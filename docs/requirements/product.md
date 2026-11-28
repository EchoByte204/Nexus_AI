# Product requirements

NEXUS AI serves researchers and technical users who need to work across documents and data, compare findings, and return to the evidence behind an answer. A first user should be able to create an isolated workspace, upload a small document corpus, ask an evidence-based question, and open its citations at the source location. When the workspace provides insufficient evidence, the system must explain that limit.

The first local milestone covers document ingestion and cited answers through Phase 08. The current single-user app runs on loopback without sign-in. Shared and hosted use require authentication and authorization. Local ingestion supports TXT, Markdown, searchable PDF, DOCX, PPTX, HTML, CSV, and JSON. Scanned PDFs use the later OCR path. Further source families include images, structured tables and diagrams, audio/video transcripts, websites, and code repositories. Direct database and API connectors need separate access and execution requirements.

| ID | Product behavior |
| --- | --- |
| FR-01 | Authenticate users and authorize workspace operations using verified membership and roles. |
| FR-02 | Upload and validate sources, inspect processing status, retry eligible failures, and delete sources. Each accepted revision has a distinct version. |
| FR-03 | Preserve original files and record extraction versions, source locations, and processing status so evidence can be traced. |
| FR-04 | Represent documents as locatable sections and reproducible chunks with metadata and hierarchy. |
| FR-05 | Retrieve workspace evidence through dense, BM25, hybrid, and reranked routes with comparable outputs and token-budgeted context. Keep a simple baseline. |
| FR-06 | Return structured answers with resolvable evidence citations and an explicit abstention or uncertainty state when support is insufficient. |
| FR-07 | Support conversations, follow-up resolution, summaries, and inspectable persistent memory with correction and deletion controls. |
| FR-08 | Support query rewriting, multi-query, hierarchical, corrective, and adaptive retrieval within an explicit resource budget. |
| FR-09 | Retrieve graph and multimodal evidence with source provenance, including visual regions, tables, and diagrams. |
| FR-10 | Access inference and embeddings through typed provider contracts with usage accounting and bounded calls. |
| FR-11 | Execute authorized typed tools, including approved MCP integrations, with isolation and explicit approvals for external effects. |
| FR-12 | Run cancellable, bounded agent workflows. A supervisor must be able to coordinate specialist roles, typed handoffs, and shared budgets. |
| FR-13 | Produce multi-stage research reports that distinguish supported findings, disagreements, uncertainty, and proposed hypotheses. |
| FR-14 | Compare retrieval, generation, verification, and agent strategies through reproducible experiments. |
| FR-15 | Provide knowledge management, conversation, research, graph exploration, data/code analysis, execution monitoring, and evaluation interfaces as their underlying capabilities become available. |

The later intelligence controller can offer fast answers, analytical answers, and deep research. Strategy selection depends on intent, evidence, user preference, tool authorization, and remaining budget.

The research objective is to test whether adaptive retrieval and bounded agent coordination improve answer correctness, evidence quality, and task completion under comparable cost and latency. Use reproducible comparisons against fixed retrieval and single-agent baselines. [Evaluation strategy](../architecture/evaluation-strategy.md)

See [traceability](traceability.md) for phase and acceptance evidence.
