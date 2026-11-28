import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, TypedDict

STOP = {
    "a", "about", "an", "and", "any", "are", "as", "at", "be", "been", "by", "can",
    "could", "did", "do", "does", "for", "from", "had", "has", "have", "how", "i",
    "in", "into", "is", "it", "its", "me", "more", "of", "on", "or", "our", "please",
    "should", "show", "tell", "than", "that", "the", "them", "there", "these", "they",
    "this", "those", "to", "us", "was", "were", "what", "when", "where", "which", "who",
    "will", "with", "would", "you", "compare", "contrast", "summarize", "explain",
    "give", "details", "document", "documents", "find", "said", "says", "sources",
}


@dataclass(frozen=True)
class Candidate:
    id: str
    source_id: str
    body: str


class AdaptiveTrace(TypedDict):
    passes: Literal[0, 1, 2]
    reason: Literal["strong_match", "weak_match", "no_match", "limited_sources", "no_sources", "needs_context"]
    used_context: bool
    rewrite: str | None
    new_candidates: int
    retry_failed: bool


def terms(text: str) -> list[str]:
    result = []
    for token in re.findall(r"[^\W_]+", text.casefold()):
        if token in STOP or (len(token) == 1 and not token.isdigit()):
            continue
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
            token = token[:-1]
        result.append(token)
    return result


def resolve_context(question: str, previous: str) -> tuple[set[str], bool]:
    query = set(terms(question))
    follow_up = bool(re.search(r"\b(it|its|that|they|them|those|former|latter)\b", question.lower()))
    context = set(terms(previous)) - query if follow_up or len(query) <= 1 else set()
    return context, follow_up


def search(
    question: str, corpus: Iterable[Candidate], *, compare: bool = False, previous: str = "",
    limit: int | None = None,
) -> list[str]:
    query = set(terms(question))
    context, follow_up = resolve_context(question, previous)
    if not query:
        return []
    documents = [(item, Counter(terms(item.body))) for item in corpus]
    if not documents:
        return []
    average = max(1, sum(tokens.total() for _, tokens in documents) / len(documents))
    df = Counter(term for _, tokens in documents for term in query | context if term in tokens)
    viable = query & df.keys()
    if not viable:
        return []
    ranked = []
    for item, tokens in documents:
        matching = query & tokens.keys()
        has_context = not context or bool(context & tokens.keys())
        if not matching or (follow_up and context and not has_context):
            continue
        if not compare and len(matching) < min(len(query), 2):
            continue
        size = tokens.total()
        normalization = 1.2 * (0.25 + 0.75 * size / average)
        score = 0.0
        for term in sorted((query | context) & tokens.keys()):
            frequency = tokens[term]
            idf = math.log1p((len(documents) - df[term] + 0.5) / (df[term] + 0.5))
            factor = 1 if term in query else 0.45
            score += factor * idf * frequency * 2.2 / (frequency + normalization)
        ranked.append((score, item))
    ranked.sort(key=lambda row: row[0], reverse=True)
    return select_passages([item for _, item in ranked], compare=compare, limit=limit)


def select_passages(
    ranked: list[Candidate], *, compare: bool, limit: int | None = None
) -> list[str]:
    selected = []
    seen_sources: set[str] = set()
    seen_text: set[str] = set()
    limit = limit if limit is not None else (6 if compare else 3)
    for unique_sources in ((True, False) if compare else (False,)):
        for item in ranked:
            signature = " ".join(item.body.casefold().split())
            if signature in seen_text or (unique_sources and item.source_id in seen_sources):
                continue
            selected.append(item.id)
            seen_sources.add(item.source_id)
            seen_text.add(signature)
            if len(selected) == limit:
                return selected
    return selected


def fuse_rankings(*rankings: list[str], k: int = 60) -> list[str]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        seen = set()
        for position, item in enumerate(ranking, 1):
            if item in seen:
                continue
            seen.add(item)
            scores[item] = scores.get(item, 0.0) + 1 / (k + position)
    return sorted(scores, key=lambda item: scores[item], reverse=True)


def is_heading(text: str) -> bool:
    words = re.findall(r"[^\W\d_]+", text)
    return (
        0 < len(words) <= 12
        and not re.search(r"\d|[.!?=:%]", text)
        and all(word[0].isupper() or word.casefold() in STOP for word in words)
        and any(word[0].isupper() for word in words)
    )


def quotation(question: str, body: str) -> str:
    query = set(terms(question))
    parts = list(re.finditer(r"\S.*?(?=(?<=[.!?])\s|\n|$)", body))
    if not parts:
        return body
    anchor = max(
        range(len(parts)),
        key=lambda index: (len(query & set(terms(parts[index].group()))), not is_heading(parts[index].group())),
    )
    start = parts[anchor].start()
    end = parts[anchor].end()
    if is_heading(parts[anchor].group()):
        for nearby in parts[anchor + 1:anchor + 4]:
            end = nearby.end()
            if not is_heading(nearby.group()):
                break
    excerpt = body[start:end].strip()
    if len(excerpt) > 360:
        limit = excerpt.rfind(" ", 300, 361)
        excerpt = excerpt[:limit if limit >= 0 else 360].rstrip()
    return excerpt
