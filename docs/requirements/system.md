# System requirements

| ID | Requirement | Verification principle |
| --- | --- | --- |
| NFR-01 | Enforce workspace isolation on API, worker, persistence, search, cache, object, graph, memory, download, and export paths. | Negative access tests use at least two workspaces, pooled connections, and membership changes. |
| NFR-02 | Persist authoritative job state and define retry, cancellation, idempotency, and recovery behavior. | Interrupted and duplicate work leaves consistent durable outcomes. |
| NFR-03 | Link citations to authorized, immutable source versions and precise evidence locations. | Citations reopen the intended passage or region and become unavailable when access or underlying data is removed. |
| NFR-04 | Use typed boundaries, replaceable adapters, reproducible dependencies, and architecture decision records. | Offline contract checks, static checks, and reproducible installation support review. |
| NFR-05 | Version evaluation datasets, transformations, prompts, models, and run configurations. | A run manifest identifies inputs and allows the comparison to be repeated. |
| NFR-06 | Bound wall time, retries, model calls, tool calls, iterations, tokens, and spending for applicable workflows. | Exhaustion, concurrency, and cancellation scenarios produce documented outcomes and usage records. |
| NFR-07 | Correlate requests, jobs, retrieval, inference, and tools without collecting secrets or raw private content by default. | Synthetic trace reviews confirm correlation and redaction. |
| NFR-08 | Measure latency, resource use, and reliability against a documented workload. | Record P50, P95, and P99 with workload, environment, and failures. |
| NFR-09 | Define retention, access revocation, and deletion for originals, derived artifacts, caches, memory, graph data, and backups. | Verify that revoked content becomes inaccessible and that cleanup follows the approved policy. |
| NFR-10 | Make core UI flows usable by keyboard and expose status and errors accessibly. | Exercise navigation, status, errors, and citation access in browser acceptance checks. |
| NFR-11 | Validate untrusted files and model/tool outputs, restrict network and tool capabilities, and keep secrets server-side. | Defensive fixtures and permission tests confirm configured limits and refusal behavior. |

Approval of numerical limits belongs to the phase that first relies on each limit. Specify upload size and processing limits in Phase 03, benchmark corpus and quality thresholds in Phases 05–08, workflow budgets in Phases 13–17, and production workload, retention, recovery, and latency objectives before the affected release. Set an initial development retention and deletion policy before using real workspace data.
