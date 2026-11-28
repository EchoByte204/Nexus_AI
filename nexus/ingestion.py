"""A durable queue for source ingestion with atomic publication."""

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from threading import Event, Thread

from fastapi import HTTPException

from . import graph, knowledge, visual
from .documents import DocumentError, Passage, extract
from .model_gateway import ModelGateway
from .store import Store
from .workspace_tools import WorkspaceTools

MAX_WAITING_FILES = 12
MAX_STAGED_BYTES = 64 * 1024**2
_FIELDS = "id, name, visual, status, cancel_requested, retryable, result, error, created, started, finished"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedUpload:
    passages: list[Passage]
    links: list[list[graph.Link]]
    existing: dict | None


class Ingestion:
    def __init__(self, store: Store, gateway: ModelGateway):
        self.store = store
        self.gateway = gateway
        self._wake = Event()
        self._stop = Event()
        self._worker: Thread | None = None

    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._stop.clear()
        self._worker = Thread(target=self._run, name="nexus-ingestion", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._worker:
            self._worker.join(2)

    def prepare(self, workspace: str, name: str, original: bytes, use_vision: bool) -> PreparedUpload:
        with self.store.connect() as conn:
            WorkspaceTools(self.store, workspace).require_access(conn)
            prior = knowledge.already_visual(conn, workspace, name, original) if use_vision else None
        if prior:
            return PreparedUpload([], [], prior)
        passages = visual.extract(workspace, name, original, self.gateway) if use_vision else extract(name, original)
        return PreparedUpload(passages, [graph.extract(item.body) for item in passages], None)

    @staticmethod
    def publish(conn, workspace: str, name: str, original: bytes, use_vision: bool, prepared: PreparedUpload) -> dict:
        if prepared.existing:
            current = knowledge.already_visual(conn, workspace, name, original)
            if current:
                return current
            raise HTTPException(409, "The source changed during processing. Retry the upload.")
        return knowledge.save_document(
            conn, workspace, name, original, prepared.passages, prepared.links, visual=bool(use_vision),
        )

    def enqueue(self, workspace: str, name: str, original: bytes, use_vision: bool) -> str:
        digest = hashlib.sha256(original).hexdigest()
        with self.store.connect(write=True) as conn:
            WorkspaceTools(self.store, workspace).require_access(conn)
            existing = conn.execute(
                """SELECT id FROM ingestion_jobs WHERE workspace_id = ? AND name = ? AND digest = ? AND visual = ?
                   AND status IN ('queued', 'running')""",
                (workspace, name, digest, use_vision),
            ).fetchone()
            if existing:
                return existing["id"]
            stats = conn.execute(
                """SELECT COALESCE(SUM(length(original)), 0) AS bytes,
                   COALESCE(SUM(status IN ('queued', 'running')), 0) AS waiting
                   FROM ingestion_jobs WHERE workspace_id = ?""", (workspace,),
            ).fetchone()
            if stats["waiting"] >= MAX_WAITING_FILES or stats["bytes"] + len(original) > MAX_STAGED_BYTES:
                raise HTTPException(429, "The upload queue is full. Clear failed uploads or wait for processing.")
            job = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO ingestion_jobs(id, workspace_id, name, digest, visual, original, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'queued')""",
                (job, workspace, name, digest, use_vision, original),
            )
        self._wake.set()
        return job

    def report(self, workspace: str, job: str | None = None):
        with self.store.connect() as conn:
            WorkspaceTools(self.store, workspace).require_access(conn)
            if job:
                row = conn.execute(
                    f"SELECT {_FIELDS} FROM ingestion_jobs WHERE workspace_id = ? AND id = ?", (workspace, job),
                ).fetchone()
                return self._public(row) if row else None
            rows = conn.execute(
                f"""SELECT {_FIELDS} FROM ingestion_jobs WHERE workspace_id = ?
                    ORDER BY created DESC, rowid DESC LIMIT 40""",
                (workspace,),
            ).fetchall()
            return [self._public(row) for row in rows]

    @staticmethod
    def _public(row) -> dict:
        return dict(row) | {"result": json.loads(row["result"]) if row["result"] else None}

    def cancel(self, workspace: str, job: str) -> None:
        with self.store.connect(write=True) as conn:
            WorkspaceTools(self.store, workspace).require_access(conn)
            changed = conn.execute(
                """UPDATE ingestion_jobs SET cancel_requested = 1,
                       status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
                       original = CASE WHEN status = 'queued' THEN NULL ELSE original END,
                       finished = CASE WHEN status = 'queued' THEN CURRENT_TIMESTAMP ELSE finished END
                   WHERE id = ? AND workspace_id = ? AND status IN ('queued', 'running')""",
                (job, workspace),
            ).rowcount
            if not changed:
                raise HTTPException(409, "This upload is no longer active.")

    def retry(self, workspace: str, job: str) -> None:
        with self.store.connect(write=True) as conn:
            WorkspaceTools(self.store, workspace).require_access(conn)
            request = conn.execute(
                "SELECT * FROM ingestion_jobs WHERE id = ? AND workspace_id = ?", (job, workspace),
            ).fetchone()
            if request is None or not request["retryable"] or request["original"] is None:
                raise HTTPException(409, "This upload cannot be retried.")
            waiting = conn.execute(
                """SELECT COUNT(*) FROM ingestion_jobs WHERE workspace_id = ? AND status IN ('queued', 'running')""",
                (workspace,),
            ).fetchone()[0]
            if waiting >= MAX_WAITING_FILES:
                raise HTTPException(429, "Wait for an active upload before retrying.")
            changed = conn.execute(
                """UPDATE OR IGNORE ingestion_jobs SET status = 'queued', retryable = 0, cancel_requested = 0,
                       error = NULL, started = NULL, finished = NULL WHERE id = ?""", (job,),
            ).rowcount
            if not changed:
                raise HTTPException(409, "An equivalent upload is already queued.")
        self._wake.set()

    def dismiss(self, workspace: str, job: str) -> None:
        with self.store.connect(write=True) as conn:
            WorkspaceTools(self.store, workspace).require_access(conn)
            changed = conn.execute(
                "DELETE FROM ingestion_jobs WHERE id = ? AND workspace_id = ? AND status NOT IN ('queued', 'running')",
                (job, workspace),
            ).rowcount
        if not changed:
            raise HTTPException(409, "Only a finished upload can be dismissed.")

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._claim()
                if job:
                    self._process(job)
                    continue
            except Exception:
                logger.exception("The source worker could not advance an upload.")
            self._wake.wait(0.5)
            self._wake.clear()

    def _claim(self) -> dict | None:
        with self.store.connect(write=True) as conn:
            conn.execute(
                """UPDATE ingestion_jobs SET status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'interrupted' END,
                       retryable = NOT cancel_requested, original = CASE WHEN cancel_requested THEN NULL ELSE original END,
                       error = CASE WHEN cancel_requested THEN NULL ELSE 'The previous worker stopped.' END,
                       finished = CURRENT_TIMESTAMP
                   WHERE status = 'running' AND started < datetime('now', '-3 minutes')""",
            )
            job = conn.execute(
                """UPDATE ingestion_jobs SET status = 'running', started = CURRENT_TIMESTAMP
                   WHERE id = (SELECT id FROM ingestion_jobs WHERE status = 'queued' ORDER BY created, rowid LIMIT 1)
                   RETURNING *""",
            ).fetchone()
            return dict(job) if job else None

    def _process(self, job: dict) -> None:
        workspace, name, original, use_vision = (job[key] for key in ("workspace_id", "name", "original", "visual"))
        tools = WorkspaceTools(self.store, workspace)
        try:
            prepared = self.prepare(workspace, name, original, use_vision)
            with self.store.connect(write=True) as conn:
                tools.require_access(conn)
                state = conn.execute("SELECT status, cancel_requested FROM ingestion_jobs WHERE id = ?", (job["id"],)).fetchone()
                if state is None or state["status"] != "running":
                    return
                if state["cancel_requested"]:
                    self._failure(conn, job, "cancelled", None, False)
                elif self._stop.is_set():
                    self._failure(conn, job, "interrupted", "The worker stopped before publishing this source.", True)
                else:
                    result = self.publish(conn, workspace, name, original, use_vision, prepared)
                    conn.execute(
                        """UPDATE ingestion_jobs SET status = 'completed', original = NULL, result = ?,
                               finished = CURRENT_TIMESTAMP WHERE id = ?""", (json.dumps(result), job["id"]),
                    )
        except (DocumentError, HTTPException) as error:
            detail = error.detail if isinstance(error, HTTPException) else str(error)
            with self.store.connect(write=True) as conn:
                retryable = isinstance(error, HTTPException) and (error.status_code == 409 or error.status_code >= 500)
                self._failure(conn, job, "failed", str(detail), retryable)
        except Exception:
            logger.exception("An upload processing step failed.")
            with self.store.connect(write=True) as conn:
                self._failure(conn, job, "failed", "The source could not be processed.", True)

    @staticmethod
    def _failure(conn, job: dict, status: str, error: str | None, retryable: bool) -> None:
        conn.execute(
            """UPDATE ingestion_jobs SET
                   status = CASE WHEN cancel_requested THEN 'cancelled' ELSE ? END,
                   error = CASE WHEN cancel_requested THEN NULL ELSE ? END,
                   retryable = CASE WHEN cancel_requested THEN 0 ELSE ? END,
                   original = CASE WHEN cancel_requested OR NOT ? THEN NULL ELSE original END,
                   finished = CURRENT_TIMESTAMP WHERE id = ? AND status = 'running'""",
            (status, error, retryable, retryable, job["id"]),
        )
