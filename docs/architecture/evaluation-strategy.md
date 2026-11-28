# Evaluation strategy

Establish baselines as each capability appears. Begin with versioned fixtures for ingestion and document locations, then add labeled retrieval queries and answerable and unanswerable generation questions. Use synthetic, licensed, or approved data and keep development and held-out splits separate.

| Layer | Baseline and measurements |
| --- | --- |
| Ingestion and chunking | Parser and source-location fixtures, deterministic chunking, extraction accuracy, failures, evidence coverage, latency |
| Retrieval and ranking | Exact dense and direct BM25 baselines, then hybrid and reranked comparisons. Report Recall@K, Precision@K, MRR, nDCG, and latency at stated cutoffs. |
| Grounded generation | Fixed retrieval and prompt baseline. Score correctness, faithfulness, relevance, citation accuracy and support coverage, and abstention on insufficient evidence. |
| Conversation and memory | Compare standalone and context-resolved requests. Sample retention, irrelevant memory, stale memory, and deletion. |
| Agents and tools | Compare fixed RAG, a bounded single-agent workflow, and coordinated specialist roles under matched budgets. Report completion, tool success, evidence quality, termination, cost, and latency. |
| Operational checks | Measure P50, P95, and P99 latency with the workload identified. Record isolation, policy outcomes, and resource limits. |

Use a run manifest with dataset and split versions, source transformations, model and provider identifiers, prompt versions, application version, parameters, random seeds where applicable, hardware, timeouts, usage, and failures. Keep the same query set and effective budget when comparing configurations. Report paired per-query or per-task differences, the number of samples, and uncertainty where the sample supports it. Review representative misses, unsupported claims, and abstentions. Use human review and deterministic citation checks alongside any model-based scoring.

Prioritized comparisons include fixed versus alternative chunking, dense versus BM25, hybrid fusion, reranking, context resolution, adaptive versus fixed retrieval, and single-agent versus multi-agent execution. Graph, multimodal, and model tuning comparisons follow their respective capabilities. Set gates after establishing baselines and before looking at held-out results. See the [requirements map](../requirements/traceability.md).

Routine CI uses deterministic test adapters, fixtures, and local services. Paid experiment runs require explicit approval and record actual spend separately from any forecast.

## First retrieval benchmark

The [versioned development fixture](../../nexus/benchmarks/retrieval-v1.json) contains 16 pre-split fictional passages and 18 labeled queries. The [validation fixture](../../nexus/benchmarks/retrieval-validation-v1.json) uses a different fictional corpus and 16 different questions. Both include literal matches, paraphrases, questions with two relevant passages, and questions whose answers are absent. The runner uses the same keyword, semantic, hybrid, reranked hybrid, and adaptive methods as normal conversation in standalone answer mode. The fixtures measure retrieval independently of file parsing, follow-up resolution, and answer generation.

Run either benchmark from the Evaluation Lab. Recall, precision, MRR, and nDCG at rank three average answerable cases. No-evidence cases are measured separately as correct abstentions or false positives. Precision always divides by three, even when the retriever returns fewer passages. Retrieval timing includes query encoding and reranking where used. The run records shared passage indexing separately. The JSON export includes results, expected labels, dataset and source-code fingerprints, model revisions, runtime metadata, and timing. Keep both fixtures fixed when comparing methods. Add realistic held-out data before selecting a production strategy.

Adaptive and reranked hybrid use the same models, relevance cutoff, and maximum of three returned passages in this benchmark. Adaptive may score up to 12 additional candidates after the initial 12, so the comparison reports latency and retry frequency alongside ranking and abstention metrics. The JSON export includes each adaptive case's retry reason and candidate count.
