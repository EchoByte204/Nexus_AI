import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from .retrieval import AdaptiveTrace

EvidenceSize = Literal["compact", "standard", "expanded"]
TOKEN_LIMITS = {"compact": 512, "standard": 1024, "expanded": 2048}
TOKENIZER_PATH = Path(".nexus/models/bge-small-en-v1.5-aa8f8b0/tokenizer.json")
logger = logging.getLogger(__name__)


class EvidencePassage(TypedDict):
    id: str
    source_id: str
    name: str
    version: int
    location: str
    body: str


class ContextEntry(TypedDict):
    id: str
    ref: str
    included: bool


class PackedPassage(TypedDict):
    ref: str
    source: str
    version: int
    location: str
    text: str


class ContextRecord(TypedDict):
    size: EvidenceSize
    unit: str
    tokenizer: str | None
    limit: int
    used: int
    entries: list[ContextEntry]
    adaptive: NotRequired[AdaptiveTrace]


@dataclass(frozen=True)
class ContextAssembler:
    measure: Callable[[str], int]
    unit: str
    tokenizer: str | None = None

    @classmethod
    def local(cls) -> "ContextAssembler":
        if TOKENIZER_PATH.is_file():
            try:
                from tokenizers import Tokenizer

                tokenizer = Tokenizer.from_file(str(TOKENIZER_PATH))
                tokenizer.no_truncation()
                tokenizer.no_padding()
            except Exception:
                logger.warning("Could not load the local evidence tokenizer. Using byte limits.", exc_info=True)
            else:
                return cls(
                    lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids),
                    "tokens", "BGE small WordPiece",
                )
        return cls(lambda text: len(text.encode("utf-8")), "bytes")

    def pack(self, passages: Sequence[EvidencePassage], size: EvidenceSize) -> ContextRecord:
        limit = TOKEN_LIMITS[size] if self.unit == "tokens" else TOKEN_LIMITS[size] * 4
        evidence = []
        entries = []
        used = 0
        for rank, passage in enumerate(passages, 1):
            ref = f"E{rank}"
            item = context_item(ref, passage)
            # Count the complete serialized packet including reference labels and source metadata.
            candidate_size = self.measure(serialize_context([*evidence, item]))
            included = candidate_size <= limit
            if included:
                evidence.append(item)
                used = candidate_size
            entries.append({"id": passage["id"], "ref": ref, "included": included})
        return {
            "size": size, "unit": self.unit, "tokenizer": self.tokenizer,
            "limit": limit, "used": used, "entries": entries,
        }


def serialize_context(entries: list[PackedPassage]) -> str:
    return json.dumps(entries, ensure_ascii=False, separators=(",", ":")) if entries else ""


def context_item(ref: str, passage: EvidencePassage) -> PackedPassage:
    return {
        "ref": ref,
        "source": passage["name"],
        "version": passage["version"],
        "location": passage["location"],
        "text": passage["body"],
    }
