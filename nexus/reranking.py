from hashlib import file_digest
from importlib.util import find_spec
from pathlib import Path
from threading import Lock

from .retrieval import Candidate

RERANKER_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
RERANKER_REVISION = "a09144355adeed5f58c8ed011d209bf8ee5a1fec"
RERANKER_PATH = Path(".nexus/models/minilm-l6-a091443")
RERANKER_WEIGHTS = "onnx/model_quantized.onnx"
RERANKER_SHA256 = "e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe"
RERANKER_FILES = ("tokenizer.json", RERANKER_WEIGHTS)
RERANKER_LIMIT = 12
RERANKER_MIN_LOGIT = 0.0


class RetrievalUnavailable(RuntimeError):
    pass


class PassageReranker:
    def __init__(self, path: Path = RERANKER_PATH):
        self.path = path
        self._runtime = None
        self._lock = Lock()

    @property
    def available(self) -> bool:
        return all((self.path / name).is_file() for name in RERANKER_FILES) and all(
            find_spec(package) for package in ("onnxruntime", "tokenizers", "numpy")
        )

    def _load(self):
        if self._runtime is None:
            if not self.available:
                raise RetrievalUnavailable("Reranked search requires the local reranking model.")
            import onnxruntime as ort
            from tokenizers import Tokenizer

            weights = self.path / RERANKER_WEIGHTS
            with weights.open("rb") as file:
                if file_digest(file, "sha256").hexdigest() != RERANKER_SHA256:
                    raise RetrievalUnavailable("The reranking model could not be verified. Reinstall it.")
            tokenizer = Tokenizer.from_file(str(self.path / "tokenizer.json"))
            tokenizer.enable_truncation(max_length=512)
            tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            session = ort.InferenceSession(str(weights), sess_options=options, providers=["CPUExecutionProvider"])
            self._runtime = (tokenizer, session)
        return self._runtime

    def score(self, question: str, candidates: list[Candidate]) -> list[float]:
        if not candidates:
            return []
        import numpy as np

        scores = []
        with self._lock:
            try:
                tokenizer, session = self._load()
                inputs = [item.name for item in session.get_inputs()]
                for start in range(0, len(candidates), 4):
                    encoding = tokenizer.encode_batch(
                        [(question, item.body) for item in candidates[start : start + 4]],
                    )
                    values = {
                        "input_ids": [item.ids for item in encoding],
                        "attention_mask": [item.attention_mask for item in encoding],
                        "token_type_ids": [item.type_ids for item in encoding],
                    }
                    feed = {name: np.asarray(values[name], dtype=np.int64) for name in inputs}
                    scores.extend(session.run(["logits"], feed)[0].reshape(-1).tolist())
            except RetrievalUnavailable:
                raise
            except Exception as error:
                raise RetrievalUnavailable("The local reranker could not score these passages.") from error
        return scores

    def rank(self, question: str, candidates: list[Candidate]) -> list[Candidate]:
        shortlist = candidates[:RERANKER_LIMIT]
        scores = self.score(question, shortlist)
        ranked = sorted(zip(scores, shortlist, strict=True), key=lambda pair: pair[0], reverse=True)
        return [candidate for score, candidate in ranked if score >= RERANKER_MIN_LOGIT]
