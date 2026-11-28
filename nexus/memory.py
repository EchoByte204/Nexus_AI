import sqlite3

from fastapi import HTTPException

from .knowledge import get_evidence, history
from .retrieval import quotation

MAX_SAVED = 100
RECAP_TURNS = 12
RECAP_PASSAGES = 6


def list_saved(conn: sqlite3.Connection, workspace: str) -> list[dict]:
    return [dict(row) for row in conn.execute(
        """SELECT c.id, s.id AS source_id, s.name, v.version, c.location, c.body, m.note,
                  v.version < (SELECT MAX(other.version) FROM versions other WHERE other.source_id = s.id) AS older_version
           FROM saved_evidence m
           JOIN chunks c ON c.id = m.chunk_id JOIN versions v ON v.id = c.version_id
           JOIN sources s ON s.id = v.source_id
           WHERE m.workspace_id = ? AND s.workspace_id = ?
           ORDER BY m.created DESC, m.rowid DESC""",
        (workspace, workspace),
    )]


def save_passage(conn: sqlite3.Connection, workspace: str, chunk: str, note: str | None) -> dict:
    if not get_evidence(conn, workspace, [chunk]):
        raise HTTPException(404, "Evidence not found.")
    existing = conn.execute(
        "SELECT 1 FROM saved_evidence WHERE workspace_id = ? AND chunk_id = ?", (workspace, chunk),
    ).fetchone()
    if not existing:
        count = conn.execute("SELECT COUNT(*) FROM saved_evidence WHERE workspace_id = ?", (workspace,)).fetchone()[0]
        if count >= MAX_SAVED:
            raise HTTPException(409, "This workspace already has 100 saved passages. Remove one before saving another.")
        conn.execute("INSERT INTO saved_evidence(workspace_id, chunk_id, note) VALUES (?, ?, ?)",
                     (workspace, chunk, note or ""))
    elif note is not None:
        conn.execute("UPDATE saved_evidence SET note = ? WHERE workspace_id = ? AND chunk_id = ?",
                     (note, workspace, chunk))
    return {"id": chunk}


def remove_passage(conn: sqlite3.Connection, workspace: str, chunk: str) -> None:
    conn.execute("DELETE FROM saved_evidence WHERE workspace_id = ? AND chunk_id = ?", (workspace, chunk))


def recap(conn: sqlite3.Connection, workspace: str, thread: str) -> dict:
    turns = history(conn, workspace, thread, limit=RECAP_TURNS)
    questions = [{"id": turn["id"], "question": turn["question"]} for turn in turns]
    passages = []
    seen = set()
    for turn in reversed(turns):
        answer = turn["generated"]
        supported = {
            claim["ref"]: claim["quote"] for claim in answer["claims"]
        } if answer and answer["status"] == "answered" else {}
        for evidence in turn["evidence"]:
            if evidence["id"] in seen or (supported and evidence["ref"] not in supported):
                continue
            excerpt = supported.get(evidence["ref"]) or quotation(turn["question"], evidence["body"])
            if len(excerpt) > 320:
                excerpt = excerpt[:320].rstrip() + "…"
            passages.append({
                "id": evidence["id"], "exchange_id": turn["id"], "name": evidence["name"],
                "location": evidence["location"], "version": evidence["version"], "excerpt": excerpt,
            })
            seen.add(evidence["id"])
            if len(passages) == RECAP_PASSAGES:
                return {"questions": questions, "evidence": passages}
    return {"questions": questions, "evidence": passages}
