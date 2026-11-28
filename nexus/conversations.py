import json
import re
import sqlite3
import uuid
from dataclasses import dataclass

from fastapi import HTTPException

from .retrieval import terms

MAX_THREADS = 50
MEMORY_LOOKBACK = 8
REFERENCE = re.compile(r"\b(?:it|its|they|them|those|these|former|latter)\b", re.IGNORECASE)
CONTINUATION = re.compile(r"^(?:and\b|what else\b|how long\b|how many\b|how much\b|when\b)", re.IGNORECASE)
PIVOT = re.compile(r"^(?:what|how) about\b", re.IGNORECASE)


@dataclass(frozen=True)
class Focus:
    exchange_id: int
    hint: str
    evidence: tuple[str, ...]
    pivot: bool


def list_threads(conn: sqlite3.Connection, workspace: str) -> list[dict]:
    return [dict(row) for row in conn.execute(
        """SELECT id, title, is_default FROM conversations WHERE workspace_id = ?
           ORDER BY is_default DESC, created, rowid""",
        (workspace,),
    )]


def require_thread(conn: sqlite3.Connection, workspace: str, thread: str | None) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id, title, is_default FROM conversations WHERE workspace_id = ? AND id = ?",
        (workspace, workspace if thread is None else thread),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Conversation not found.")
    return row


def create_thread(conn: sqlite3.Connection, workspace: str, title: str) -> dict:
    if conn.execute("SELECT COUNT(*) FROM conversations WHERE workspace_id = ?", (workspace,)).fetchone()[0] >= MAX_THREADS:
        raise HTTPException(409, "This workspace already has 50 conversations.")
    key = uuid.uuid4().hex
    conn.execute("INSERT INTO conversations(id, workspace_id, title) VALUES (?, ?, ?)", (key, workspace, title))
    return {"id": key, "title": title, "is_default": 0}


def needs_reference(question: str) -> bool:
    return bool(REFERENCE.search(question) and len(terms(question)) <= 2)


def current_evidence(raw_ids: str, current_ids: set[str]) -> tuple[str, ...]:
    ranked: list[str] = json.loads(raw_ids)
    # Avoid changing the apparent subject when the strongest supporting source has been superseded.
    if not ranked or ranked[0] not in current_ids:
        return ()
    return tuple(key for key in ranked if key in current_ids)


def focus_for(conn: sqlite3.Connection, thread: str, question: str, current_ids: set[str]) -> Focus | None:
    pivot = bool(PIVOT.search(question))
    if not (pivot or REFERENCE.search(question) or (len(terms(question)) <= 2 and CONTINUATION.search(question))):
        return None
    recent = conn.execute(
        """SELECT id, question, evidence_ids, follow_up_to FROM exchanges WHERE conversation_id = ?
           AND evidence_ids != '[]' ORDER BY id DESC LIMIT ?""",
        (thread, MEMORY_LOOKBACK),
    ).fetchall()
    eligible = {
        row["id"]: (row, current_evidence(row["evidence_ids"], current_ids))
        for row in recent
    }
    if not recent:
        return None
    row, backed = eligible[recent[0]["id"]]
    if not backed:
        return None
    question_hint = row["question"][:320]
    previous = eligible.get(row["follow_up_to"])
    if previous and previous[1] and not PIVOT.search(row["question"]):
        question_hint += " " + previous[0]["question"][:240]
    return Focus(row["id"], question_hint, backed, pivot)
