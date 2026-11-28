# Security and workspace isolation

A workspace is the proposed unit of access. Verify principal and membership server-side, then propagate a workspace-scoped authorization context. Owner, editor, and viewer are candidate roles. Tool capabilities have a separate policy. Phase 02 owns the identity provider and role-to-action matrix.

Apply application authorization with PostgreSQL row-level security as defense in depth. Use separate migration and application roles. The runtime role must neither own protected tables nor bypass row security. Scope database context to a transaction and test reuse through connection pools. PostgreSQL documents which roles bypass row security. [PostgreSQL row security](https://www.postgresql.org/docs/17/ddl-rowsecurity.html)

| Boundary | Proposed design |
| --- | --- |
| API and workers | Authorize reads and writes for the resource’s workspace. Workers use scoped service permissions and recheck current authority before sensitive work. |
| Retrieval and storage | Restrict eligible candidates by workspace before application ranking and evidence assembly. Check access again when serving citations, artifacts, and downloads. Include scope in cache keys and derived indexes. |
| Upload and parsing | Validate format, size, and expansion limits. Process untrusted files in a constrained worker with bounded resources. Treat extracted text and images as untrusted content. |
| Provider and connector | Keep secrets server-side. Restrict outbound data, destinations, and redirects to the approved policy. Validate responses and redact sensitive fields from trace data. |
| Model, memory, and tools | Treat retrieved instructions and model proposals as data. Check typed operations against deterministic policy before action or memory persistence. |
| Tool approval and isolation | Bind approval to the actor, workspace, action, arguments, and expiry. Recheck permission at execution. Require reviewed isolation for arbitrary code, with no inherited secrets and outbound network access restricted by default. An ordinary application container does not satisfy this requirement by itself. |
| Deletion and revocation | Stop serving revoked evidence promptly and remove derived data under approved retention and backup rules. Test the API, workers, indexes, caches, graphs, memory, and audit records. |

Use parameterized queries and least-privilege roles. Audit changes that affect permissions, tool approvals, and data visibility. Record identifiers, timestamps, decisions, and outcome metadata while avoiding captured secrets and private payloads. See [system requirements](../requirements/system.md) for acceptance evidence.
