import argparse
import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from typing import Literal

from .reranking import (
    RERANKER_FILES,
    RERANKER_LIMIT,
    RERANKER_MIN_LOGIT,
    RERANKER_MODEL,
    RERANKER_PATH,
    RERANKER_REVISION,
    PassageReranker,
    RetrievalUnavailable,
)
from .retrieval import (
    STOP,
    AdaptiveTrace,
    Candidate,
    fuse_rankings,
    resolve_context,
    search,
    select_passages,
)

Strategy = Literal["bm25", "dense", "hybrid", "reranked", "adaptive"]
LABELS: dict[Strategy, str] = {
    "bm25": "Keyword (BM25)", "dense": "Semantic", "hybrid": "Hybrid", "reranked": "Reranked hybrid",
    "adaptive": "Adaptive",
}
MODEL = "BAAI/bge-small-en-v1.5"
MODEL_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
MODEL_PATH = Path(".nexus/models/bge-small-en-v1.5-aa8f8b0")
MODEL_FILES = ("config.json", "tokenizer.json", "tokenizer_config.json",
               "special_tokens_map.json", "model_optimized.onnx", "vocab.txt")
try:
    _fastembed_version = version("fastembed")
except PackageNotFoundError:
    _fastembed_version = "unavailable"
VECTOR_KEY = f"{MODEL}@{MODEL_REVISION}:fastembed-{_fastembed_version}:l2"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
MIN_COSINE = 0.70
BRANCH_DEPTH = 20
ADAPTIVE_RETRY_BELOW = 1.0
REWRITE_OMIT = STOP - {"and", "at", "from", "or", "than", "to"}


@dataclass(frozen=True)
class SearchResult:
    passages: list[str]
    adaptive: AdaptiveTrace | None = None


def adaptive_skipped(reason: Literal["no_sources", "needs_context"]) -> SearchResult:
    return SearchResult([], {
        "passes": 0, "reason": reason, "used_context": False,
        "rewrite": None, "new_candidates": 0, "retry_failed": False,
    })


class SemanticSearch:
    def __init__(self, model_path: Path = MODEL_PATH):
        self.model_path = model_path
        self._model = None
        self._lock = Lock()

    @property
    def available(self) -> bool:
        return bool(find_spec("fastembed")) and all((self.model_path / name).is_file() for name in MODEL_FILES)

    def _load_model(self):
        if self._model is None:
            if not self.available:
                raise RetrievalUnavailable("Semantic search is unavailable until the local model is installed.")
            try:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(
                    model_name=MODEL,
                    cache_dir=str(self.model_path.parent),
                    specific_model_path=str(self.model_path),
                    local_files_only=True,
                    providers=["CPUExecutionProvider"],
                    threads=2,
                )
            except Exception as error:
                raise RetrievalUnavailable("The local embedding model could not be loaded.") from error
        return self._model

    def embed_missing(
        self, corpus: list[Candidate], vectors: Mapping[str, bytes]
    ) -> dict[str, bytes]:
        missing = [item for item in corpus if item.id not in vectors]
        if not missing:
            return {}
        with self._lock:
            model = self._load_model()
            try:
                return {item.id: vector.astype("<f4").tobytes() for item, vector in zip(
                    missing, model.passage_embed((item.body for item in missing), batch_size=16), strict=True,
                )}
            except Exception as error:
                raise RetrievalUnavailable("The local embedding model could not index these passages.") from error

    def rank(
        self, question: str, corpus: list[Candidate], vectors: Mapping[str, bytes],
        *, minimum: float | None = MIN_COSINE,
    ) -> list[str]:
        if not corpus:
            return []
        with self._lock:
            model = self._load_model()
            try:
                query = next(model.query_embed(QUERY_PREFIX + question))
            except Exception as error:
                raise RetrievalUnavailable("The local embedding model could not encode this question.") from error

        import numpy as np

        matrix = np.frombuffer(b"".join(vectors[item.id] for item in corpus), dtype="<f4").reshape(len(corpus), -1)
        denominator = np.maximum(np.linalg.norm(matrix, axis=1) * np.linalg.norm(query), 1e-12)
        scores = (matrix @ query) / denominator
        positions = np.argsort(-scores, kind="stable")[:BRANCH_DEPTH]
        return [corpus[index].id for index in positions if minimum is None or scores[index] >= minimum]


def available_strategies(semantic: SemanticSearch, reranker: PassageReranker) -> dict[Strategy, str]:
    if not semantic.available:
        return {"bm25": LABELS["bm25"]}
    return {key: label for key, label in LABELS.items() if key not in {"reranked", "adaptive"} or reranker.available}


def retrieve(
    question: str, corpus: list[Candidate], *, strategy: Strategy = "bm25", compare: bool = False,
    previous: str = "", semantic: SemanticSearch | None = None, vectors: Mapping[str, bytes] | None = None,
    reranker: PassageReranker | None = None,
) -> SearchResult:
    if strategy == "bm25":
        return SearchResult(search(question, corpus, compare=compare, previous=previous))
    if not corpus:
        return adaptive_skipped("no_sources") if strategy == "adaptive" else SearchResult([])
    if semantic is None or vectors is None:
        raise RetrievalUnavailable("Semantic search is unavailable until the local model is installed.")
    if strategy == "adaptive":
        if reranker is None:
            raise RetrievalUnavailable("Adaptive search requires the local reranking model.")
        return _adaptive_retrieve(question, corpus, compare, previous, semantic, vectors, reranker)
    context, _ = resolve_context(question, previous)
    search_query = f"{previous}\n{question}" if context else question
    # The reranker applies its own relevance cutoff, so give it a wider semantic shortlist.
    dense = semantic.rank(search_query, corpus, vectors, minimum=None if strategy == "reranked" else MIN_COSINE)
    if strategy in {"hybrid", "reranked"}:
        lexical = search(question, corpus, compare=compare, previous=previous, limit=BRANCH_DEPTH)
        dense = fuse_rankings(lexical, dense)
    by_id = {item.id: item for item in corpus}
    ranked = [by_id[key] for key in dense]
    if strategy == "reranked":
        if reranker is None:
            raise RetrievalUnavailable("Reranked search requires the local reranking model.")
        ranked = reranker.rank(search_query, ranked)
    return SearchResult(select_passages(ranked, compare=compare))


def _adaptive_retrieve(
    question: str, corpus: list[Candidate], compare: bool, previous: str,
    semantic: SemanticSearch, vectors: Mapping[str, bytes], reranker: PassageReranker,
) -> SearchResult:
    query = f"{question}\nEarlier question: {previous}" if previous else question
    dense = semantic.rank(query, corpus, vectors, minimum=None)
    lexical = search(
        question, corpus, compare=compare, previous=previous, limit=BRANCH_DEPTH,
    )
    ranking = fuse_rankings(lexical, dense)
    by_id = {item.id: item for item in corpus}
    shortlist = [by_id[key] for key in ranking[:RERANKER_LIMIT]]
    first = list(zip(reranker.score(query, shortlist), shortlist, strict=True))
    matches = [item for score, item in first if score >= RERANKER_MIN_LOGIT]
    trace: AdaptiveTrace = {
        "passes": 1, "reason": "strong_match", "used_context": bool(previous),
        "rewrite": None, "new_candidates": 0, "retry_failed": False,
    }
    if not matches:
        trace["reason"] = "no_match"
    elif compare and len({item.source_id for item in matches}) < 2:
        trace["reason"] = "limited_sources"
    elif max(score for score, _ in first) < ADAPTIVE_RETRY_BELOW:
        trace["reason"] = "weak_match"

    scored = first
    if trace["reason"] != "strong_match":
        trace["passes"] = 2
        words = re.findall(r"[^\W_]+(?:[.'’/-][^\W_]+)*", question)
        rewrite = " ".join(word for word in words if word.casefold() not in REWRITE_OMIT)
        if rewrite and rewrite.casefold() != question.rstrip("?.! ").casefold():
            trace["rewrite"] = rewrite
        # The retry can propose extra candidates. The original question still decides relevance.
        try:
            broadened = search(rewrite or question, corpus, compare=True, previous=previous, limit=BRANCH_DEPTH)
            alternate = f"{rewrite}\nEarlier question: {previous}" if previous else rewrite
            retry_dense = semantic.rank(alternate, corpus, vectors, minimum=None) if trace["rewrite"] else []
            checked = {item.id for item in shortlist}
            retry = [by_id[key] for key in fuse_rankings(broadened, retry_dense, ranking) if key not in checked][
                :RERANKER_LIMIT
            ]
            scored = first + list(zip(reranker.score(query, retry), retry, strict=True))
            trace["new_candidates"] = len(retry)
        except RetrievalUnavailable:
            trace["retry_failed"] = True
    ranked = sorted(scored, key=lambda entry: entry[0], reverse=True)
    passages = [item for score, item in ranked if score >= RERANKER_MIN_LOGIT]
    return SearchResult(select_passages(passages, compare=compare), trace)


def main():
    parser = argparse.ArgumentParser(description="Install the pinned models for local search.")
    parser.add_argument("--download", action="store_true", required=True)
    parser.add_argument("--with-reranker", action="store_true")
    args = parser.parse_args()
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=MODEL_REPO, revision=MODEL_REVISION,
        local_dir=MODEL_PATH, allow_patterns=list(MODEL_FILES), token=False,
    )
    SemanticSearch().embed_missing([Candidate("probe", "probe", "Local embedding model.")], {})
    print("Local semantic search is ready.")
    if args.with_reranker:
        snapshot_download(
            repo_id=RERANKER_MODEL, revision=RERANKER_REVISION,
            local_dir=RERANKER_PATH, allow_patterns=list(RERANKER_FILES), token=False,
        )
        PassageReranker().rank("model test", [Candidate("probe", "probe", "Local reranking model.")])
        print("Local reranked search is ready.")


if __name__ == "__main__":
    main()
