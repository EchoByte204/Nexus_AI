# Architecture overview

The proposed backend is a modular monolith. The API and worker share one codebase, application contracts, and persistence boundaries. A worker keeps parsing and indexing off the request path while leaving the deployment and module model simple. [Monolith ADR](../adr/0001-modular-monolith.md)

```mermaid
flowchart TD
    Client["Web or API client"] --> API["FastAPI and workspace authorization"]
    API --> Services["Application services"]
    Services --> Jobs["Ingestion and durable job state"]
    Jobs --> Queue["Redis coordination"]
    Queue --> Worker["Worker: parse, chunk, index"]
    Services --> Controller["Intelligence controller"]
    Controller --> Retrieval["Retrieve, rerank, build context"]
    Controller --> Agents["Bounded agent workflows"]
    Agents --> Retrieval
    Agents --> Tools["Tool policy and isolated executor"]
    Agents --> Answer["Grounded generation and verification"]
    Retrieval --> Answer
    Answer --> Gateway["Typed model interfaces and gateway"]
    Worker --> Gateway
    Jobs --> DB[("PostgreSQL")]
    Worker --> DB
    Worker --> Originals[("Original file storage")]
    Retrieval --> DB
```

PostgreSQL owns application metadata, including job state, and supports vector retrieval when pgvector is introduced. Redis supports coordination and caching. A storage adapter handles originals and extracted artifacts. The local development adapter uses a persistent volume. The API acknowledges durable work before workers handle it, with reconciliation when dispatch or processing fails.

Organize code by capability. Application services use typed interfaces for databases, providers, storage, and execution. Modules exchange public contracts and identifiers. Each module owns its persistence implementation.

| Capability group | Ownership |
| --- | --- |
| Identity and workspaces | Principals, membership, roles, authorization context |
| Documents and ingestion | Sources, versions, artifacts, parser adapters, ingestion jobs |
| Knowledge representation | Sections, chunks, locations, transformation lineage |
| Embeddings and retrieval | Embedding and retrieval contracts, vector and lexical search, fusion |
| Reranking and context | Ordering, deduplication, evidence selection, token budgets |
| Generation and verification | Answer structure, citation resolution, evidence assessment |
| Conversation and memory | Messages, summaries, memory promotion and invalidation |
| Graph and multimodal | Graph relations, visual evidence, source locations |
| Intelligence and agents | Strategy selection, typed plans, transitions, cancellation |
| Model adapters | Capabilities, inference, budgets, provider usage |
| Tools and MCP | Registry, approval and execution policy, adapters |
| Evaluation | Datasets, runs, metrics and baseline comparisons |

The first retrieval path is an authenticated query over indexed workspace content, followed by evidence selection and structured generation. Simple requests can continue using that path as the controller gains analytical and deep research modes. Each mode uses the same authorization, provenance, and budget contracts.

PostgreSQL-based graph storage, direct BM25, and a custom typed workflow engine are initial candidates. Dedicated services such as Neo4j and S3-compatible storage and orchestration frameworks should enter when workload or deployment evidence warrants them. [Decision index](../adr/README.md)
