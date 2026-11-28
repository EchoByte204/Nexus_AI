# ADR 0008 — Local dense, hybrid, and reranked retrieval

**Status:** Implemented for the local app

The current app runs the [quantized BGE small English model](https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/tree/aa8f8b060edb00e03bfdd08813a2949946c8ba55) using FastEmbed and ONNX Runtime. Model installation is explicit and optional. Document and query inference use only local files and the CPU.

SQLite caches embeddings by passage and model revision. A new source version invalidates its previous vectors, and source deletion cascades. Exact cosine ranking over the current workspace passages avoids introducing a new database for the local app. Evaluate pgvector when there is a hosted database or an indexing workload to support.

The semantic branch filters cosine scores below 0.70. This is a provisional selection threshold. Hybrid ranks the union of the keyword and semantic branches using reciprocal rank fusion. It can still return keyword hits that fail semantic filtering. The development comparison did not establish a reason to change the default from keyword search.

Reranked hybrid exposes a wider semantic candidate list, then scores up to 12 fused candidates with a [quantized MiniLM cross-encoder](https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/tree/a09144355adeed5f58c8ed011d209bf8ee5a1fec). The model runs locally and filters scores below a raw logit of zero. This cutoff is a starting point and is not a calibrated probability. The separate validation set showed a recall and latency tradeoff, so reranking remains selectable. The [evidence packer](0005-model-interfaces-and-budgets.md) applies its budget after ranking.

Adaptive search starts with reranked hybrid and includes context from the active conversation when the follow-up can be resolved. It runs one retry if the first pass has no accepted matches, its best logit is below 1.0, or a comparison has matches from only one source. The second pass broadens keyword retrieval and uses a compact deterministic rewrite for semantic retrieval when that rewrite changes the query. Fusion proposes up to 12 unseen candidates. The reranker evaluates them using the original question and any resolved context, with the same zero cutoff. The method keeps first-pass matches if the retry fails. It deduplicates final passages and uses the existing evidence budget.
