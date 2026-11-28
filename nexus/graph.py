"""Local graph index with passage-backed, workspace-scoped edges."""
import hashlib
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from itertools import groupby
from typing import Literal

from .store import LATEST_VERSION, Store

EXTRACTOR_VERSION = 1
NODE_PAGE = 24
NEIGHBOR_PAGE = 12
EVIDENCE_PAGE = 8
MAX_MENTIONS = 16
MAX_RELATIONS = 8
Kind = Literal["all", "entity", "document"]

RULES = {
    "supplied": (r"supply|supplies|supplied|provide[ds]?", r"supplied|provided"),
    "manufactured": (r"manufacture[ds]?", r"manufactured"),
    "developed": (r"develop(?:s|ed)?|design(?:s|ed)?", r"developed|designed"),
    "authored": (r"author(?:s|ed)?|writes?|wrote", r"authored|written"),
    "founded": (r"founded|founds", r"founded"),
    "approved": (r"approve[ds]?", r"approved"),
    "leads": (r"leads|led", r"led"),
    "operates": (r"operate[ds]?", r"operated"),
    "uses": (r"uses|used", r"used"),
    "depends_on": (r"depends on|relies on", ""),
    "works_for": (r"works for", ""),
    "part_of": (r"is part of|are part of", ""),
    "based_in": (r"is based in|are based in", ""),
}
ACTIVE = [f"(?P<{label}>{forms[0]})" for label, forms in RULES.items()]
PASSIVE = [
    rf"(?P<by_{label}>(?:is|are|was|were) (?:{forms[1]}) by)"
    for label, forms in RULES.items() if forms[1]
]
CONNECTOR = re.compile(r"(?<=\s)(?:" + "|".join(PASSIVE + ACTIVE) + r")(?=\s)", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
NAME = re.compile(r"(?<![\w@./-])[A-ZÀ-ÖØ-Þ][\w+’'-]*(?:[ \t]+[A-ZÀ-ÖØ-Þ][\w+’'-]*){0,5}")
PHRASE = re.compile(r"[\w+.#'’&/-]+(?: [\w+.#'’&/-]+){0,7}")
UNCERTAIN = re.compile(
    r"\b(?:no|not|never|may|might|could|would|should|can|cannot|if|unless|whether|without|allegedly|reportedly|"
    r"supposedly|rumou?red|planned|proposed|expected|will|shall)\b|n['’]t\b",
    re.IGNORECASE,
)
CLAUSE = re.compile(
    r"\b(?:and|or|but|because|which|that|where|when|while|although|after|before|according|"
    r"is|are|was|were|did|does|has|have|had)\b",
    re.IGNORECASE,
)
ARTICLE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
GENERIC = {
    "a", "an", "the", "i", "he", "she", "it", "we", "they", "their", "you", "this", "these", "that", "those",
    "some", "chapter", "figure", "table", "page", "note", "source", "subject", "object", "overview",
    "introduction", "conclusion", "summary", "results", "appendix", "references", "however",
}
PRONOUNS = {"its", "his", "her", "our", "their", "my", "your", "this", "that", "those", "these"}


@dataclass(frozen=True)
class Link:
    left: str | None
    predicate: str
    right: str
    start: int
    end: int


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def entity_id(label: str) -> str:
    return "e:" + hashlib.sha256(normalize(label).encode()).hexdigest()[:32]


def _phrase(value: str) -> str:
    decoration = " \t*\"'\x60“”"
    return ARTICLE.sub("", " ".join(value.strip(decoration).split())).strip(decoration)


def _label(label: str) -> bool:
    return (
        2 <= len(label) <= 100
        and bool(PHRASE.fullmatch(label))
        and any(character.isalpha() for character in label)
        and normalize(label) not in GENERIC
    )


def _relation(sentence: str) -> tuple[str, str, str] | None:
    if len(sentence) > 300 or sentence.endswith("?") or UNCERTAIN.search(sentence):
        return None
    clean = sentence.strip(" .!\"“”")
    matches = list(CONNECTOR.finditer(clean))
    if len(matches) != 1:
        return None
    match = matches[0]
    left, right = _phrase(clean[:match.start()]), _phrase(clean[match.end():])
    if not all(
        _label(label) and not CLAUSE.search(label) and label.split()[0].casefold() not in PRONOUNS
        for label in (left, right)
    ):
        return None
    if normalize(left) == normalize(right):
        return None
    predicate = match.lastgroup
    assert predicate is not None
    if predicate.startswith("by_"):
        return right, predicate[3:], left
    return left, predicate, right


def _sentences(body: str):
    start = 0
    for divider in SENTENCE_END.finditer(body):
        yield start, divider.start()
        start = divider.end()
    yield start, len(body)


def extract(body: str) -> list[Link]:
    mentions: dict[str, Link] = {}
    relations: dict[tuple[str, str, str], Link] = {}
    for start, end in _sentences(body):
        raw = body[start:end]
        start += len(raw) - len(raw.lstrip())
        sentence = raw.strip()
        end = start + len(sentence)
        relation = _relation(sentence)
        named = []
        relation_names: set[str] = set()
        if relation:
            left, predicate, right = relation
            relation_names.update((normalize(left), normalize(right)))
            if len(relations) < MAX_RELATIONS:
                relations.setdefault((normalize(left), predicate, normalize(right)), Link(left, predicate, right, start, end))
            named.extend((left, right))
        if sentence.startswith("#"):
            named.append(_phrase(sentence.lstrip("#").rstrip(".")))
        for match in NAME.finditer(sentence):
            label = _phrase(match.group())
            if not any(name.startswith(normalize(label) + " ") for name in relation_names):
                named.append(label)
        for label in named:
            if len(mentions) < MAX_MENTIONS and _label(label):
                mentions.setdefault(normalize(label), Link(None, "mentions", label, start, end))
    return [*relations.values(), *mentions.values()]


def remove_version(conn: sqlite3.Connection, version: str) -> None:
    conn.execute("DELETE FROM graph_links WHERE chunk_id IN (SELECT id FROM chunks WHERE version_id = ?)", (version,))
    conn.execute("DELETE FROM graph_index WHERE version_id = ?", (version,))


def index_version(
    conn: sqlite3.Connection, version: str, source: str, name: str, passages: list[tuple[str, list[Link]]],
) -> None:
    remove_version(conn, version)
    conn.executemany(
        """INSERT INTO graph_links
           (chunk_id, left_id, left_label, predicate, right_id, right_label, start, end)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            (chunk, entity_id(link.left) if link.left else f"d:{source}", link.left or name,
             link.predicate, entity_id(link.right), link.right, link.start, link.end)
            for chunk, links in passages for link in links
        ),
    )
    conn.execute("INSERT INTO graph_index VALUES (?, ?)", (version, EXTRACTOR_VERSION))


def backfill(store: Store, workspace: str) -> None:
    with store.connect() as conn:
        pending = conn.execute(
            f"""SELECT v.id AS version, c.id AS chunk, c.body
                FROM sources s JOIN workspaces w ON w.id = s.workspace_id
                JOIN versions v ON v.source_id = s.id JOIN chunks c ON c.version_id = v.id
                LEFT JOIN graph_index g ON g.version_id = v.id
                WHERE s.workspace_id = ? AND w.owner_id = ? AND {LATEST_VERSION}
                  AND (g.revision IS NULL OR g.revision != ?)
                ORDER BY v.id, c.ordinal""",
            (workspace, store.owner_id, EXTRACTOR_VERSION),
        ).fetchall()
    for version, group in groupby(pending, key=lambda row: row["version"]):
        passages = [(row["chunk"], extract(row["body"])) for row in group]
        with store.connect(write=True) as conn:
            current = conn.execute(
                f"""SELECT s.id, s.name FROM versions v JOIN sources s ON s.id = v.source_id
                    JOIN workspaces w ON w.id = s.workspace_id LEFT JOIN graph_index g ON g.version_id = v.id
                    WHERE v.id = ? AND s.workspace_id = ? AND w.owner_id = ? AND {LATEST_VERSION}
                      AND (g.revision IS NULL OR g.revision != ?)""",
                (version, workspace, store.owner_id, EXTRACTOR_VERSION),
            ).fetchone()
            if current:
                index_version(conn, version, current["id"], current["name"], passages)


VISIBLE = f"""
WITH visible_links AS (
    SELECT g.*, c.ordinal, c.location, s.id AS source_id, s.name AS source, v.version
    FROM graph_links g JOIN chunks c ON c.id = g.chunk_id JOIN versions v ON v.id = c.version_id
    JOIN sources s ON s.id = v.source_id
    WHERE s.workspace_id = :workspace AND {LATEST_VERSION}
)
"""
NODES = """
, labels AS (
    SELECT left_id AS id, left_label AS label FROM visible_links WHERE predicate != 'mentions'
    UNION ALL
    SELECT right_id, right_label FROM visible_links
), nodes AS (
    SELECT 'd:' || id AS id, name AS label, 'document' AS kind FROM sources WHERE workspace_id = :workspace
    UNION ALL
    SELECT id, MIN(label) AS label, 'entity' AS kind FROM labels GROUP BY id
)
"""


def _page(rows: list[sqlite3.Row], key: str, limit: int, offset: int) -> dict:
    return {
        key: [dict(row) for row in rows[:limit]],
        "previous_offset": max(0, offset - limit) if offset else None,
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def nodes(conn: sqlite3.Connection, workspace: str, query: str, kind: Kind, offset: int) -> dict:
    conn.create_function("graph_normalize", 1, normalize, deterministic=True)
    rows = conn.execute(
        VISIBLE + NODES + """
        SELECT id, label, kind FROM nodes
        WHERE (:kind = 'all' OR kind = :kind) AND (:query = '' OR instr(graph_normalize(label), :query) > 0)
        ORDER BY CASE WHEN :query != '' AND graph_normalize(label) = :query THEN 0 ELSE 1 END,
                 CASE kind WHEN 'entity' THEN 0 ELSE 1 END, label COLLATE NOCASE, id
        LIMIT :limit OFFSET :offset
        """,
        {"workspace": workspace, "query": normalize(query), "kind": kind, "limit": NODE_PAGE + 1, "offset": offset},
    ).fetchall()
    return _page(rows, "nodes", NODE_PAGE, offset)


def neighbors(conn: sqlite3.Connection, workspace: str, node: str, offset: int) -> dict | None:
    params = {"workspace": workspace, "node": node, "limit": NEIGHBOR_PAGE + 1, "offset": offset}
    selected = conn.execute(VISIBLE + NODES + "SELECT * FROM nodes WHERE id = :node", params).fetchone()
    if selected is None:
        return None
    rows = conn.execute(
        VISIBLE + NODES + """
        , connections AS (
            SELECT left_id, predicate, right_id, COUNT(*) AS support
            FROM visible_links WHERE left_id = :node OR right_id = :node
            GROUP BY left_id, predicate, right_id
        )
        SELECT links.left_id, links.right_id, links.predicate, links.support,
               neighbor.id, neighbor.label, neighbor.kind
        FROM connections links
        JOIN nodes neighbor ON neighbor.id = CASE WHEN links.left_id = :node THEN links.right_id ELSE links.left_id END
        ORDER BY (links.predicate = 'mentions'), links.support DESC, neighbor.label COLLATE NOCASE,
                 links.predicate, links.left_id, links.right_id
        LIMIT :limit OFFSET :offset
        """,
        params,
    ).fetchall()
    return {"node": dict(selected), **_page(rows, "connections", NEIGHBOR_PAGE, offset)}


def evidence(
    conn: sqlite3.Connection, workspace: str, left: str, predicate: str, right: str, offset: int,
) -> dict:
    rows = conn.execute(
        VISIBLE + """
        SELECT chunk_id, source_id, source, version, visible_links.location,
               substr(c.body, start + 1, end - start) AS quote
        FROM visible_links JOIN chunks c ON c.id = chunk_id
        WHERE left_id = :left AND predicate = :predicate AND right_id = :right
        ORDER BY source COLLATE NOCASE, source_id, visible_links.ordinal
        LIMIT :limit OFFSET :offset
        """,
        {"workspace": workspace, "left": left, "predicate": predicate, "right": right,
         "limit": EVIDENCE_PAGE + 1, "offset": offset},
    ).fetchall()
    return _page(rows, "evidence", EVIDENCE_PAGE, offset)
