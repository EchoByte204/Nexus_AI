"""Read-only, workspace-bound tools shared by Nexus workflows and MCP."""

import sqlite3
from dataclasses import dataclass

from . import graph, knowledge
from .retrieval import Candidate, quotation, search
from .semantic import SemanticSearch, retrieve
from .store import Store


@dataclass(frozen=True)
class WorkspaceTools:
    store: Store
    workspace: str

    def require_access(self, conn: sqlite3.Connection) -> None:
        if conn.execute(
            "SELECT 1 FROM workspaces WHERE id = ? AND owner_id = ?", (self.workspace, self.store.owner_id),
        ).fetchone() is None:
            raise ValueError("The requested workspace is unavailable.")

    def sources(self) -> list[dict]:
        with self.store.connect() as conn:
            self.require_access(conn)
            return knowledge.list_documents(conn, self.workspace)

    def snapshot(self, *, include_vectors: bool = False) -> tuple[list[Candidate], dict[str, bytes]]:
        with self.store.connect() as conn:
            self.require_access(conn)
            candidates = knowledge.search_inputs(conn, self.workspace)
            vectors = knowledge.cached_vectors(conn, self.workspace) if include_vectors else {}
            return candidates, vectors

    def find(self, question: str, limit: int) -> list[dict]:
        corpus, _ = self.snapshot()
        return self._quotes(question, search(question, corpus, limit=limit))

    def hybrid(self, question: str, limit: int, engine: SemanticSearch) -> list[dict]:
        corpus, vectors = self.snapshot(include_vectors=True)
        vectors.update(engine.embed_missing(corpus, vectors))
        matches = retrieve(question, corpus, strategy="hybrid", semantic=engine, vectors=vectors).passages
        return self._quotes(question, matches[:limit])

    def _quotes(self, question: str, ids: list[str]) -> list[dict]:
        with self.store.connect() as conn:
            self.require_access(conn)
            passages = knowledge.get_evidence(conn, self.workspace, ids)
            return [
                {"chunk_id": item["id"], "name": item["name"], "source_id": item["source_id"],
                 "version": item["version"], "location": item["location"], "quote": quotation(question, item["body"])}
                for item in passages
            ]

    def passage(self, chunk: str) -> dict:
        return self.passages([chunk])[0]

    def passages(self, chunks: list[str]) -> list[dict]:
        with self.store.connect() as conn:
            self.require_access(conn)
            passages = knowledge.get_evidence(conn, self.workspace, chunks)
            if len(passages) != len(chunks):
                raise ValueError("The requested passage is unavailable.")
            return passages

    def graph_nodes(self, query: str) -> dict:
        graph.backfill(self.store, self.workspace)
        with self.store.connect() as conn:
            self.require_access(conn)
            return graph.nodes(conn, self.workspace, query, "all", 0)

    def graph_connections(self, node: str) -> dict:
        graph.backfill(self.store, self.workspace)
        with self.store.connect() as conn:
            self.require_access(conn)
            result = graph.neighbors(conn, self.workspace, node, 0)
            if result is None:
                raise ValueError("The requested graph node is unavailable.")
            return result
