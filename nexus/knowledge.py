import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterable
from typing import Literal

from fastapi import HTTPException

from . import graph
from .conversations import needs_reference
from .documents import Passage
from .evidence_context import (
    ContextAssembler,
    ContextRecord,
    EvidencePassage,
    EvidenceSize,
    context_item,
)
from .generation import Answer, ChatTurn
from .retrieval import AdaptiveTrace, Candidate, quotation
from .semantic import VECTOR_KEY, Strategy
from .store import LATEST_VERSION as LATEST

MAX_WORKSPACE_BYTES = 64 * 1024**2
MAX_WORKSPACE_CHUNKS = 3000
MAX_SOURCES = 100
MAX_EXCHANGES = 100
CHAT_HISTORY_LIMIT = 6


def already_visual(conn: sqlite3.Connection, workspace: str, name: str, original: bytes) -> dict | None:
    row = conn.execute(
        f"""SELECT s.id, v.version FROM sources s JOIN versions v ON v.source_id = s.id
            JOIN visual_versions o ON o.version_id = v.id
            WHERE s.workspace_id = ? AND s.name = ? AND v.digest = ? AND {LATEST}""",
        (workspace, name, hashlib.sha256(original).hexdigest()),
    ).fetchone()
    return dict(row) | {"unchanged": True} if row else None


def save_document(
    conn: sqlite3.Connection, workspace: str, name: str, original: bytes, passages: list[Passage],
    graph_links: list[list[graph.Link]], *, visual: bool = False,
) -> dict:
    digest = hashlib.sha256(original).hexdigest()
    source = conn.execute(
        "SELECT id FROM sources WHERE workspace_id = ? AND name = ?", (workspace, name)
    ).fetchone()
    source_id = source["id"] if source else uuid.uuid4().hex
    current = conn.execute(
        """SELECT id, version, digest, EXISTS(SELECT 1 FROM visual_versions WHERE version_id = versions.id) AS visual
           FROM versions WHERE source_id = ? ORDER BY version DESC LIMIT 1""",
        (source_id,),
    ).fetchone()
    if current and current["digest"] == digest and (not visual or current["visual"]):
        return {"id": source_id, "version": current["version"], "unchanged": True}

    storage = conn.execute(
        """SELECT COALESCE(SUM(length(v.original)), 0) FROM versions v
           JOIN sources s ON s.id = v.source_id WHERE s.workspace_id = ?""",
        (workspace,),
    ).fetchone()[0]
    if storage + len(original) > MAX_WORKSPACE_BYTES:
        raise HTTPException(409, "This workspace is full. Delete a source or use another workspace.")
    chunks = conn.execute(
        f"""SELECT COUNT(*) FROM chunks c JOIN versions v ON v.id = c.version_id
           JOIN sources s ON s.id = v.source_id
           WHERE s.workspace_id = ? AND s.id != ? AND {LATEST}""",
        (workspace, source_id),
    ).fetchone()[0]
    if chunks + len(passages) > MAX_WORKSPACE_CHUNKS:
        raise HTTPException(409, "This workspace has too many searchable passages.")
    if not source:
        count = conn.execute(
            "SELECT COUNT(*) FROM sources WHERE workspace_id = ?", (workspace,)
        ).fetchone()[0]
        if count >= MAX_SOURCES:
            raise HTTPException(409, "This workspace has reached its source limit.")
        conn.execute("INSERT INTO sources VALUES (?, ?, ?)", (source_id, workspace, name))
    version_id = uuid.uuid4().hex
    version = current["version"] + 1 if current else 1
    conn.execute(
        "INSERT INTO versions(id, source_id, version, digest, original) VALUES (?, ?, ?, ?, ?)",
        (version_id, source_id, version, digest, original),
    )
    if visual:
        conn.execute("INSERT INTO visual_versions VALUES (?)", (version_id,))
    chunks = [(uuid.uuid4().hex, version_id, i, passage.location, passage.body) for i, passage in enumerate(passages)]
    conn.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?)", chunks)
    graph.index_version(
        conn, version_id, source_id, name, [(chunk[0], links) for chunk, links in zip(chunks, graph_links, strict=True)],
    )
    if current:
        conn.execute(
            "DELETE FROM passage_vectors WHERE chunk_id IN (SELECT id FROM chunks WHERE version_id = ?)",
            (current["id"],),
        )
        graph.remove_version(conn, current["id"])
    return {"id": source_id, "version": version, "unchanged": False}


def list_documents(conn: sqlite3.Connection, workspace: str) -> list[dict]:
    rows = conn.execute(
        f"""SELECT s.id, s.name, v.version, v.created,
           (SELECT COUNT(*) FROM chunks c WHERE c.version_id = v.id) AS passages
           FROM sources s JOIN versions v ON v.source_id = s.id
           WHERE s.workspace_id = ? AND {LATEST} ORDER BY s.name COLLATE NOCASE""",
        (workspace,),
    )
    return [dict(row) for row in rows]


def get_evidence(conn: sqlite3.Connection, workspace: str, ids: Iterable[str]) -> list[EvidencePassage]:
    result = []
    for chunk_id in ids:
        row = conn.execute(
            """SELECT c.id, c.location, c.body, s.id AS source_id, s.name, v.version
               FROM chunks c JOIN versions v ON v.id = c.version_id
               JOIN sources s ON s.id = v.source_id WHERE s.workspace_id = ? AND c.id = ?""",
            (workspace, chunk_id),
        ).fetchone()
        if row:
            result.append(dict(row))
    return result


def render_exchange(conn: sqlite3.Connection, workspace: str, row: sqlite3.Row) -> dict:
    exchange = {
        "id": row["id"], "question": row["question"], "mode": row["mode"],
        "follow_up_to": row["follow_up_to"], "strategy": row["strategy"], "created": row["created"],
    }
    if row["mode"] == "chat":
        chat = conn.execute(
            "SELECT reply AS text, model FROM exchange_chat_replies WHERE exchange_id = ?", (row["id"],),
        ).fetchone()
        return {**exchange, "chat": dict(chat), "summary": chat["text"], "evidence": [],
                "context": None, "generated": None}
    evidence = get_evidence(conn, workspace, json.loads(row["evidence_ids"]))
    context = json.loads(row["context_details"]) if row["context_details"] is not None else None
    refs = {entry["id"]: entry["ref"] for entry in context["entries"] if entry["included"]} if context else {}
    if not evidence and context and context["entries"] and not refs:
        summary = "The matching passages were too large for this evidence limit. Try a larger evidence size."
    elif not evidence and row["follow_up_to"] is None and needs_reference(row["question"]):
        summary = "Which subject do you mean? Name it in the question or ask in the conversation where it was discussed."
    elif not evidence:
        summary = "I couldn’t find enough support in this workspace. Try a more specific question or add a source."
    elif row["mode"] == "compare":
        summary = (
            "I found passages in multiple sources for comparison."
            if len({item["source_id"] for item in evidence}) > 1
            else "I found relevant passages in one source. Add another source for a comparison."
        )
    else:
        summary = "These passages are the closest matches in your sources."
    return {
        **exchange, "summary": summary,
        "evidence": [
            {
                **item,
                "ref": refs.get(item["id"]),
                # A lexical excerpt can miss an answer inside a semantic match.
                "quote": quotation(row["question"], item["body"]) if row["strategy"] == "bm25" else item["body"],
            }
            for item in evidence
        ],
        "context": {
            "size": context["size"], "unit": context["unit"], "used": context["used"], "limit": context["limit"],
            "included": sum(entry["included"] for entry in context["entries"]),
            "visible": len(evidence),
            "excluded": sum(not entry["included"] for entry in context["entries"]),
            **({"adaptive": context["adaptive"]} if "adaptive" in context else {}),
        } if context is not None else None,
        "generated": render_generated(conn, row["id"], (item["id"] for item in evidence)),
    }


def render_generated(conn: sqlite3.Connection, exchange_id: int, visible_ids: Iterable[str]) -> dict | None:
    answer = conn.execute("SELECT * FROM exchange_answers WHERE exchange_id = ?", (exchange_id,)).fetchone()
    if answer is None:
        return None
    available = set(visible_ids)
    claims = [
        {"ref": row["reference"], "text": row["text"], "quote": row["quote"]}
        for row in conn.execute(
            "SELECT * FROM answer_claims WHERE exchange_id = ? ORDER BY position", (exchange_id,),
        )
        if row["chunk_id"] in available
    ]
    status = answer["status"]
    if status == "answered" and len(claims) != answer["expected_claims"]:
        status = "source_removed"
        claims = []
    return {
        "status": status, "claims": claims, "model": answer["model"],
        "prompt_tokens": answer["prompt_tokens"], "output_tokens": answer["output_tokens"],
    }


def save_generated(conn: sqlite3.Connection, workspace: str, exchange_id: int, answer: Answer, model: str) -> dict:
    row = conn.execute(
        """SELECT e.*, c.details AS context_details FROM exchanges e
           JOIN exchange_contexts c ON c.exchange_id = e.id
           WHERE e.workspace_id = ? AND e.id = ?""",
        (workspace, exchange_id),
    ).fetchone()
    if row is None:
        raise HTTPException(409, "This conversation entry is no longer available.")
    context: ContextRecord = json.loads(row["context_details"])
    visible = {item["id"] for item in get_evidence(conn, workspace, json.loads(row["evidence_ids"]))}
    refs = {item["ref"]: item["id"] for item in context["entries"] if item["included"] and item["id"] in visible}
    if any(claim.ref not in refs for claim in answer.claims):
        answer_status = "source_removed"
        claims = ()
    else:
        answer_status = answer.status
        claims = answer.claims
    conn.execute(
        "INSERT INTO exchange_answers VALUES (?, ?, ?, ?, ?, ?)",
        (exchange_id, answer_status, model, len(claims), answer.prompt_tokens, answer.output_tokens),
    )
    conn.executemany(
        "INSERT INTO answer_claims VALUES (?, ?, ?, ?, ?, ?)",
        [(exchange_id, index, refs[claim.ref], claim.ref, claim.text, claim.quote)
         for index, claim in enumerate(claims)],
    )
    return render_exchange(conn, workspace, row)


def history(conn: sqlite3.Connection, workspace: str, thread: str, *, limit: int = MAX_EXCHANGES) -> list[dict]:
    rows = conn.execute(
        """SELECT e.*, x.details AS context_details FROM exchanges e
           LEFT JOIN exchange_contexts x ON x.exchange_id = e.id
           WHERE e.workspace_id = ? AND e.conversation_id = ?
           ORDER BY e.id DESC LIMIT ?""",
        (workspace, thread, limit),
    ).fetchall()
    return [render_exchange(conn, workspace, row) for row in reversed(rows)]


def recent_chat(
    conn: sqlite3.Connection, workspace: str, thread: str,
) -> tuple[list[ChatTurn], Literal["chat", "source"] | None]:
    rows = conn.execute(
        """SELECT e.mode, e.question, c.reply FROM exchanges e
           LEFT JOIN exchange_chat_replies c ON c.exchange_id = e.id
           WHERE e.workspace_id = ? AND e.conversation_id = ? AND (c.model IS NOT NULL OR e.mode != 'chat')
           ORDER BY e.id DESC LIMIT ?""",
        (workspace, thread, CHAT_HISTORY_LIMIT),
    ).fetchall()
    turns: list[ChatTurn] = [
        {"question": row["question"], "reply": row["reply"][:600]}
        for row in reversed(rows) if row["reply"] is not None
    ]
    latest = ("chat" if rows[0]["mode"] == "chat" else "source") if rows else None
    return turns, latest


def search_inputs(conn: sqlite3.Connection, workspace: str) -> list[Candidate]:
    rows = conn.execute(
        f"""SELECT c.id, s.id AS source_id, c.body
           FROM chunks c JOIN versions v ON v.id = c.version_id
           JOIN sources s ON s.id = v.source_id
           WHERE s.workspace_id = ? AND {LATEST} ORDER BY s.id, c.ordinal""",
        (workspace,),
    )
    return [Candidate(**dict(row)) for row in rows]


def cached_vectors(conn: sqlite3.Connection, workspace: str) -> dict[str, bytes]:
    rows = conn.execute(
        f"""SELECT x.chunk_id, x.vector FROM passage_vectors x
           JOIN chunks c ON c.id = x.chunk_id JOIN versions v ON v.id = c.version_id
           JOIN sources s ON s.id = v.source_id
           WHERE s.workspace_id = ? AND x.model_key = ? AND {LATEST}""",
        (workspace, VECTOR_KEY),
    )
    return {row["chunk_id"]: row["vector"] for row in rows}


def cache_vectors(conn: sqlite3.Connection, workspace: str, vectors: dict[str, bytes]) -> None:
    conn.executemany(
        f"""INSERT OR IGNORE INTO passage_vectors(chunk_id, model_key, vector)
           SELECT c.id, ?, ? FROM chunks c JOIN versions v ON v.id = c.version_id
           JOIN sources s ON s.id = v.source_id
           WHERE c.id = ? AND s.workspace_id = ? AND {LATEST}""",
        [(VECTOR_KEY, vector, chunk_id, workspace) for chunk_id, vector in vectors.items()],
    )


def record_exchange(
    conn: sqlite3.Connection, workspace: str, question: str, mode: str, strategy: Strategy, cites: list[str],
    context_assembler: ContextAssembler, size: EvidenceSize, *, thread: str, follow_up_to: int | None = None,
    adaptive: AdaptiveTrace | None = None,
) -> dict:
    if cites:
        # Ignore results whose source was removed or updated while retrieval was running.
        slots = ", ".join("?" * len(cites))
        available = {
            row["id"] for row in conn.execute(
                f"""SELECT c.id FROM chunks c JOIN versions v ON v.id = c.version_id
                   JOIN sources s ON s.id = v.source_id
                   WHERE s.workspace_id = ? AND c.id IN ({slots}) AND {LATEST}""",
                (workspace, *cites),
            )
        }
        cites = [chunk_id for chunk_id in cites if chunk_id in available]
    context = context_assembler.pack(get_evidence(conn, workspace, cites), size)
    if adaptive is not None:
        context["adaptive"] = adaptive
    included = [entry["id"] for entry in context["entries"] if entry["included"]]
    encoded = json.dumps(context)
    row = _insert_exchange(conn, workspace, thread, question, mode, strategy, included, encoded, follow_up_to)
    conn.execute("INSERT INTO exchange_contexts VALUES (?, ?)", (row["id"], encoded))
    return render_exchange(conn, workspace, row)


def record_chat(
    conn: sqlite3.Connection, workspace: str, thread: str, question: str, reply: str, model: str | None,
) -> dict:
    row = _insert_exchange(conn, workspace, thread, question, "chat", "bm25", [], None, None)
    conn.execute("INSERT INTO exchange_chat_replies VALUES (?, ?, ?)", (row["id"], reply, model))
    return render_exchange(conn, workspace, row)


def _insert_exchange(
    conn: sqlite3.Connection, workspace: str, thread: str, question: str, mode: str, strategy: Strategy,
    included: list[str], encoded: str | None, follow_up_to: int | None,
) -> sqlite3.Row:
    if follow_up_to is not None and not conn.execute(
        "SELECT 1 FROM exchanges WHERE conversation_id = ? AND id = ?", (thread, follow_up_to),
    ).fetchone():
        follow_up_to = None
    row = conn.execute(
        """INSERT INTO exchanges(workspace_id, conversation_id, follow_up_to, question, mode, strategy, evidence_ids)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           RETURNING *, ? AS context_details""",
        (workspace, thread, follow_up_to, question, mode, strategy, json.dumps(included), encoded),
    ).fetchone()
    conn.execute(
        """DELETE FROM exchanges WHERE conversation_id = ? AND id IN
           (SELECT id FROM exchanges WHERE conversation_id = ? ORDER BY id DESC LIMIT -1 OFFSET ?)""",
        (thread, thread, MAX_EXCHANGES),
    )
    return row


def describe_context(conn: sqlite3.Connection, workspace: str, exchange_id: int) -> dict:
    row = conn.execute(
        """SELECT x.details FROM exchange_contexts x JOIN exchanges e ON e.id = x.exchange_id
           WHERE e.workspace_id = ? AND e.id = ?""",
        (workspace, exchange_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Evidence context not found.")
    context: ContextRecord = json.loads(row["details"])
    available = {item["id"]: item for item in get_evidence(conn, workspace, (e["id"] for e in context["entries"]))}
    entries = []
    payload = []
    for entry in context["entries"]:
        passage = available.get(entry["id"])
        item = {"ref": entry["ref"], "status": "included" if entry["included"] else "over_budget"}
        if passage:
            item.update(name=passage["name"], version=passage["version"], location=passage["location"])
            if entry["included"]:
                payload.append(context_item(entry["ref"], passage))
        else:
            item["status"] = "unavailable"
        entries.append(item)
    return {**context, "entries": entries, "evidence": payload}
