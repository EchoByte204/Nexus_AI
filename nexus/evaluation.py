import hashlib
import json
import math
import platform
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median
from time import perf_counter_ns
from typing import Literal

from . import reranking, retrieval, semantic
from .reranking import PassageReranker, RetrievalUnavailable
from .retrieval import Candidate
from .semantic import LABELS, SemanticSearch, Strategy, available_strategies, retrieve

Dataset = Literal["development", "validation"]
FIXTURES = {
    "development": "retrieval-v1.json",
    "validation": "retrieval-validation-v1.json",
}
CUTOFF = 3


def score_ranking(expected: set[str], retrieved: list[str]) -> dict:
    hits = [rank for rank, item in enumerate(retrieved, 1) if item in expected]
    if not expected:
        return {"outcome": "false_positive" if retrieved else "correct_abstention", "scores": None}
    dcg = sum(1 / math.log2(rank + 1) for rank in hits)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(CUTOFF, len(expected)) + 1))
    if len(hits) == len(expected):
        outcome = "complete"
    elif hits:
        outcome = "partial"
    else:
        outcome = "miss"
    return {
        "outcome": outcome,
        "scores": {
            "recall": len(hits) / len(expected),
            "precision": len(hits) / CUTOFF,
            "reciprocal_rank": 1 / hits[0] if hits else 0.0,
            "ndcg": dcg / ideal,
        },
    }


def run_benchmark(
    strategy: Strategy, engine: SemanticSearch, reranker: PassageReranker, split: Dataset = "development",
) -> dict:
    if strategy not in available_strategies(engine, reranker):
        raise RetrievalUnavailable("Install the local model required for this retrieval method.")
    return _run_benchmarks([strategy], engine, reranker, split)[0]


def compare_retrievers(engine: SemanticSearch, reranker: PassageReranker, split: Dataset = "development") -> dict:
    return {"schema_version": 1, "runs": _run_benchmarks(list(available_strategies(engine, reranker)), engine, reranker, split)}


def _run_benchmarks(
    strategies: list[Strategy], engine: SemanticSearch, reranker: PassageReranker, split: Dataset,
) -> list[dict]:
    fixture = json.loads((Path(__file__).with_name("benchmarks") / FIXTURES[split]).read_text(encoding="utf-8"))
    canonical = json.dumps(fixture, sort_keys=True, separators=(",", ":")).encode()
    passages = {passage["id"]: passage for passage in fixture["passages"]}
    corpus = [Candidate(item["id"], item["source"], item["text"]) for item in passages.values()]
    started = perf_counter_ns()
    vectors = engine.embed_missing(corpus, {}) if any(item != "bm25" for item in strategies) else {}
    index_ms = (perf_counter_ns() - started) / 1_000_000 if vectors else None
    dataset = {
        "id": fixture["id"],
        "title": fixture["title"],
        "split": split,
        "sha256": hashlib.sha256(canonical).hexdigest(),
        "passages": len(passages),
        "questions": len(fixture["questions"]),
    }
    return [
        _run_strategy(strategy, engine, reranker, vectors, index_ms, dataset, fixture["questions"], passages, corpus)
        for strategy in strategies
    ]


def _run_strategy(strategy, engine, reranker, vectors, index_ms, dataset, questions, passages, corpus):
    results = []
    for case in questions:
        expected = set(case["expected"])
        started = perf_counter_ns()
        retrieval_result = retrieve(
            case["question"], corpus, strategy=strategy, semantic=engine, vectors=vectors, reranker=reranker,
        )
        retrieved = retrieval_result.passages[:CUTOFF]
        elapsed_ms = (perf_counter_ns() - started) / 1_000_000
        results.append({
            "id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "expected": [passages[item] for item in case["expected"]],
            "retrieved": [passages[item] for item in retrieved],
            "latency_ms": elapsed_ms,
            **({"adaptive": retrieval_result.adaptive} if retrieval_result.adaptive else {}),
            **score_ranking(expected, retrieved),
        })
    scored = [result["scores"] for result in results if result["scores"] is not None]
    unanswerable = [result for result in results if result["scores"] is None]
    abstentions = sum(result["outcome"] == "correct_abstention" for result in unanswerable)
    code = Path(retrieval.__file__).read_text(encoding="utf-8")
    if strategy != "bm25":
        code += "\n" + Path(semantic.__file__).read_text(encoding="utf-8")
    if strategy in {"reranked", "adaptive"}:
        code += "\n" + Path(reranking.__file__).read_text(encoding="utf-8")
    settings = {
        "id": strategy,
        "label": LABELS[strategy],
        "source_sha256": hashlib.sha256(code.encode()).hexdigest(),
        "cutoff": CUTOFF,
        "mode": "answer",
    }
    if strategy != "bm25":
        settings.update({
            "model": semantic.MODEL, "model_revision": semantic.MODEL_REVISION,
            "vector_key": semantic.VECTOR_KEY,
            "minimum_cosine": None if strategy in {"reranked", "adaptive"} else semantic.MIN_COSINE,
            "branch_depth": semantic.BRANCH_DEPTH, "indexing_ms_shared": index_ms,
        })
    if strategy in {"reranked", "adaptive"}:
        settings.update({
            "reranker_model": reranking.RERANKER_MODEL, "reranker_revision": reranking.RERANKER_REVISION,
            "reranker_sha256": reranking.RERANKER_SHA256, "reranker_limit": reranking.RERANKER_LIMIT,
            "reranker_minimum_logit": reranking.RERANKER_MIN_LOGIT,
        })
    if strategy == "adaptive":
        settings.update({"maximum_searches": 2, "retry_below_logit": semantic.ADAPTIVE_RETRY_BELOW})
    return {
        "schema_version": 1,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "dataset": dataset,
        "retriever": settings,
        "environment": {
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
        },
        "metrics": {
            "recall_at_3": mean(row["recall"] for row in scored),
            "precision_at_3": mean(row["precision"] for row in scored),
            "mrr_at_3": mean(row["reciprocal_rank"] for row in scored),
            "ndcg_at_3": mean(row["ndcg"] for row in scored),
            "correct_abstentions": abstentions,
            "unanswerable_questions": len(unanswerable),
            "answerable_questions": len(scored),
            "median_retrieval_ms": median(row["latency_ms"] for row in results),
            **({"second_searches": sum(row["adaptive"]["passes"] == 2 for row in results)}
               if strategy == "adaptive" else {}),
        },
        "cases": results,
    }
