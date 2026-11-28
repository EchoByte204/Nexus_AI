# Domain and data

Conversations belong to one workspace. Existing exchanges migrate into its main conversation and keep their IDs and citations. Named conversation deletion cascades through its exchanges and generated claims. Sources are stored at the workspace level and continue to serve other conversations.

For a recognized follow-up, the resolver uses the latest evidence-backed question in the same conversation and may carry one earlier question as a reference hint. It ignores a prior topic whose leading evidence is no longer in the current document versions. The original question and its reference are recorded separately. The model receives the hint solely to resolve references and must still cite selected passages.

Saved evidence is an explicit workspace reference to a source chunk and an optional user note. It preserves the saved source version and marks it when a newer version exists. Removing a saved entry leaves the source intact. Deleting the source cascades through saved entries. Notes are kept for review and are outside the generation context.

The recap is assembled when opened from up to 12 recent questions and six distinct, currently available cited excerpts in that conversation. It links back to the original message and passage, and it does not store an additional copy of the recap.

The primary evidence path is `Workspace → Source → DocumentVersion → ExtractedArtifact → Chunk → EvidenceReference → AnswerClaim`. These are conceptual contracts for later phases. Their database schemas belong to the phases introducing them.

| Concept | Identity and lifecycle |
| --- | --- |
| Workspace and membership | Workspace-owned resources carry a workspace identifier. A membership links a verified principal and applicable role to that workspace. |
| Source and version | A source is a logical item. Each revision records its immutable version identifier, original object reference, and content fingerprint. Deletion and retention still apply. |
| Artifact and chunk | An artifact records parser/configuration versions. Chunks link to artifacts and parent sections and record chunker version and location. |
| Location | Use page and span for PDFs, line or character range for text, and headings for navigation. Later formats can add table coordinates or visual regions. Define offset and coordinate conventions with each parser. |
| Embedding | Associate a chunk with the embedding model identifier, vector dimension, preprocessing signature, and index version. Rebuild or search separately across incompatible indexes. |
| Evidence and answer claim | Evidence references carry a stable source version and a precise location. Claims identify supporting evidence and may carry an explicit uncertainty state. |
| Job and agent run | Persist state, scope, attempts, deadlines, and outcomes. Assign idempotency keys to effects that may be retried. |
| Memory and graph relation | Retain source provenance, scope, and lifecycle. A proposed memory is distinct from approved persistent workspace knowledge. |

Suggested ingestion states are queued, running, succeeded, failed, and cancelled. Phase 03 will decide transition and retry rules and how work is reconciled after interruption. A repeated request should observe the same recorded operation when its idempotency key and scope match. When external outcomes are uncertain, record and reconcile that state before retrying an operation that could duplicate an effect.

Scope identifiers, cache keys, and deduplication to a workspace where they encode workspace-owned data. Deletion or revocation must prevent the affected source and derived evidence from serving before background cleanup finishes. Recheck access when resolving citations and exports. [Security architecture](security-and-isolation.md)
