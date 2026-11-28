"""Durable single-workspace research runs with a bounded specialist workflow."""

import json
import logging
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from threading import Event, Thread
from time import monotonic
from typing import Literal

from . import knowledge
from .evidence_context import ContextAssembler, EvidencePassage, context_item
from .generation import answer_question
from .model_gateway import ModelChoice, ModelGateway
from .reranking import PassageReranker, RetrievalUnavailable
from .retrieval import Candidate, fuse_rankings, quotation, select_passages, terms
from .semantic import SemanticSearch, Strategy, available_strategies, retrieve
from .store import Store
from .workspace_tools import WorkspaceTools

ResearchMode = Literal["analytical", "deep"]
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
MAX_ACTIVE = 6
MAX_SECONDS = 85
NUMBER = re.compile(r"(?<!\w)\d+(?:[.,]\d+)?(?![\w])")
logger = logging.getLogger(__name__)


class RunStopped(Exception):
    pass


@dataclass(frozen=True)
class ResearchPlan:
    queries: tuple[str, ...]
    roles: tuple[str, ...] = ("Planner", "Retriever", "Analyst", "Verifier", "Writer")


def make_plan(question: str, mode: ResearchMode) -> ResearchPlan:
    queries = [question]
    pieces = re.split(r"\s+(?:vs\.?|versus|compared with|compared to)\s+|[;\n]", question, flags=re.IGNORECASE)
    if 1 < len(pieces) <= 4:
        queries.extend(piece.strip() for piece in pieces if len(terms(piece)) >= 2)
    elif mode == "deep" and len(terms(question)) >= 3:
        queries.append("Limitations, exceptions, and disagreements about " + question)
    return ResearchPlan(tuple(dict.fromkeys(queries))[:(3 if mode == "deep" else 2)])


def possible_disagreements(evidence: list[EvidencePassage], refs: dict[str, str]) -> list[dict]:
    """Flag divergent values in otherwise identically worded statements from different sources."""
    groups = defaultdict(list)
    for passage in evidence:
        for line in re.split(r"(?<=[.!?])\s+|\n", passage["body"]):
            values = list(NUMBER.finditer(line))
            if len(values) != 1 or len(terms(line)) < 4:
                continue
            value = values[0]
            signature = " ".join(NUMBER.sub(" VALUE ", line).casefold().strip(". ").split())
            groups[signature].append((value.group(), passage["source_id"], refs[passage["id"]]))
    outcomes = []
    for observations in groups.values():
        checks = [(a, b) for a in observations for b in observations if a[0] != b[0] and a[1] != b[1] and a[2] < b[2]]
        if checks:
            left, right = checks[0]
            outcomes.append({"values": [left[0], right[0]], "refs": [left[2], right[2]]})
    return outcomes[:5]


class Research:
    def __init__(self, store: Store, gateway: ModelGateway, semantic: SemanticSearch, reranker: PassageReranker,
                 context: ContextAssembler):
        self.store = store
        self.gateway = gateway
        self.semantic = semantic
        self.reranker = reranker
        self.context = context
        self._wake = Event()
        self._stop = Event()
        self._worker: Thread | None = None

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop.clear()
        self._worker = Thread(target=self._work, daemon=True, name="nexus-research")
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._worker:
            self._worker.join(2)

    def enqueue(self, workspace: str, question: str, mode: ResearchMode, model: ModelChoice, strategy: Strategy) -> str | None:
        run = uuid.uuid4().hex
        with self.store.connect(write=True) as conn:
            active = conn.execute(
                "SELECT COUNT(*) FROM research_runs WHERE workspace_id = ? AND status IN ('queued', 'running')",
                (workspace,),
            ).fetchone()[0]
            if active >= MAX_ACTIVE:
                return None
            conn.execute(
                """INSERT INTO research_runs(id, workspace_id, question, mode, model, strategy, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'queued')""",
                (run, workspace, question, mode, model, strategy),
            )
        self._wake.set()
        return run

    def list_runs(self, workspace: str) -> list[dict]:
        with self.store.connect() as conn:
            return [dict(row) for row in conn.execute(
                """SELECT id, question, mode, model, strategy, status, cancel_requested, created, started, finished
                   FROM research_runs WHERE workspace_id = ? ORDER BY created DESC, rowid DESC LIMIT 50""",
                (workspace,),
            )]

    def get(self, workspace: str, run: str) -> dict | None:
        with self.store.connect() as conn:
            row = conn.execute("SELECT * FROM research_runs WHERE workspace_id = ? AND id = ?", (workspace, run)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["events"] = [
                dict(item) | {"data": json.loads(item["data"])}
                for item in conn.execute("SELECT * FROM research_events WHERE run_id = ? ORDER BY id", (run,))
            ]
            records = conn.execute(
                "SELECT * FROM research_evidence WHERE run_id = ? ORDER BY LENGTH(reference), reference", (run,),
            ).fetchall()
            passages = {p["id"]: p for p in knowledge.get_evidence(conn, workspace, (item["chunk_id"] for item in records))}
            result["evidence"] = [
                passages[item["chunk_id"]] | {"ref": item["reference"], "quote": item["excerpt"]}
                for item in records if item["chunk_id"] in passages
            ]
            if row["report"]:
                report = json.loads(row["report"])
                visible = {entry["ref"] for entry in result["evidence"]}
                report["findings"] = [item for item in report["findings"] if item["ref"] in visible]
                report["disagreements"] = [item for item in report["disagreements"] if set(item["refs"]) <= visible]
                if report["answer_status"] == "answered" and not report["findings"]:
                    report["answer_status"] = "source_removed"
                result["report"] = report
            return result

    def cancel(self, workspace: str, run: str) -> bool:
        with self.store.connect(write=True) as conn:
            row = conn.execute(
                "SELECT status FROM research_runs WHERE id = ? AND workspace_id = ?", (run, workspace),
            ).fetchone()
            if row is None:
                return False
            if row["status"] == "queued":
                conn.execute(
                    "UPDATE research_runs SET cancel_requested = 1, status = 'cancelled', finished = CURRENT_TIMESTAMP WHERE id = ?",
                    (run,),
                )
            elif row["status"] == "running":
                conn.execute("UPDATE research_runs SET cancel_requested = 1 WHERE id = ?", (run,))
        self._wake.set()
        return True

    def delete(self, workspace: str, run: str) -> Literal["deleted", "missing", "active"]:
        with self.store.connect(write=True) as conn:
            row = conn.execute(
                "SELECT status FROM research_runs WHERE id = ? AND workspace_id = ?", (run, workspace),
            ).fetchone()
            if row is None:
                return "missing"
            if row["status"] in {"queued", "running"}:
                return "active"
            conn.execute("DELETE FROM research_runs WHERE id = ? AND workspace_id = ?", (run, workspace))
            return "deleted"

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                run = self._claim()
                if run:
                    self._execute(run)
                    continue
            except Exception:
                logger.exception("Research worker failed to advance a run.")
            self._wake.wait(0.5)
            self._wake.clear()

    def _claim(self) -> dict | None:
        with self.store.connect(write=True) as conn:
            conn.execute(
                """UPDATE research_runs
                   SET status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'interrupted' END,
                       failure = CASE WHEN cancel_requested THEN NULL ELSE 'The previous worker stopped before publishing a report.' END,
                       finished = CURRENT_TIMESTAMP
                   WHERE status = 'running' AND started < datetime('now', '-2 minutes')""",
            )
            run = conn.execute(
                """UPDATE research_runs SET started = CURRENT_TIMESTAMP, status = 'running'
                   WHERE id = (SELECT id FROM research_runs WHERE status = 'queued' ORDER BY created, rowid LIMIT 1)
                   RETURNING *""",
            ).fetchone()
            return dict(run) if run else None

    def _event(self, run: str, role: str, state: str, detail: str, **data) -> None:
        with self.store.connect(write=True) as conn:
            conn.execute(
                "INSERT INTO research_events(run_id, role, state, detail, data) VALUES (?, ?, ?, ?, ?)",
                (run, role, state, detail, json.dumps(data)),
            )

    def _checkpoint(self, run: str, deadline: float) -> None:
        with self.store.connect() as conn:
            state = conn.execute("SELECT status, cancel_requested FROM research_runs WHERE id = ?", (run,)).fetchone()
        if self._stop.is_set() or state is None or state["status"] != "running" or state["cancel_requested"]:
            raise RunStopped
        if monotonic() >= deadline:
            raise TimeoutError("Research reached its time limit.")

    def _finish(self, run: str, status: str, failure: str | None = None, report: dict | None = None) -> None:
        with self.store.connect(write=True) as conn:
            conn.execute(
                """UPDATE research_runs SET
                       status = CASE WHEN cancel_requested THEN 'cancelled' ELSE ? END,
                       failure = CASE WHEN cancel_requested THEN NULL ELSE ? END,
                       report = CASE WHEN cancel_requested THEN NULL ELSE ? END, finished = CURRENT_TIMESTAMP
                   WHERE id = ? AND status = 'running'""",
                (status, failure, json.dumps(report) if report else None, run),
            )

    def _execute(self, run: dict) -> None:
        key, workspace = run["id"], run["workspace_id"]
        deadline = monotonic() + MAX_SECONDS
        try:
            self._checkpoint(key, deadline)
            plan = make_plan(run["question"], run["mode"])
            self._event(key, "Supervisor", "started", "Assigned specialists and set resource limits.",
                        roles=plan.roles, max_seconds=MAX_SECONDS, max_model_calls=1, max_searches=len(plan.queries))
            self._event(key, "Planner", "completed", "Prepared evidence searches.", queries=plan.queries)
            evidence, refs = self._collect(run, plan, deadline)
            self._checkpoint(key, deadline)
            disagreements = possible_disagreements(evidence, refs)
            self._event(key, "Analyst", "completed", "Compared matched statements across sources.",
                        potential_disagreements=len(disagreements), source_count=len({p["source_id"] for p in evidence}))

            answer_status, findings = "insufficient", []
            if evidence:
                self._event(key, "Verifier", "started", "Checking proposed findings against exact source passages.")
                provider = self.gateway.provider(run["model"], workspace, "nexus_research")
                if monotonic() + 56 < deadline and provider.ready():
                    started = monotonic()
                    result = answer_question(
                        provider, run["question"], [context_item(refs[passage["id"]], passage) for passage in evidence],
                        self.reranker.score if self.reranker.available else None,
                    )
                    answer_status = result.status
                    findings = [item.model_dump() for item in result.claims]
                    self._event(key, "Verifier", "completed", "Checked structured claims and citations.",
                                answer_status=result.status, model=provider.model_label, findings=len(findings),
                                prompt_tokens=result.prompt_tokens, output_tokens=result.output_tokens,
                                latency_ms=int((monotonic() - started) * 1000))
                else:
                    answer_status = "unavailable"
                    self._event(key, "Verifier", "completed", "Published source excerpts with structured synthesis unavailable.")
            self._checkpoint(key, deadline)
            self._event(key, "Writer", "completed", "Prepared the report with findings, evidence, and open questions.")
            self._finish(key, "completed", report={
                "answer_status": answer_status, "findings": findings, "disagreements": disagreements,
                "queries": plan.queries, "evidence_count": len(evidence),
            })
        except RunStopped:
            self._finish(key, "interrupted", "The run was stopped before a report was published.")
        except (TimeoutError, RetrievalUnavailable) as error:
            self._finish(key, "failed", str(error))
        except Exception:
            self._finish(key, "failed", "The research workflow failed. You can start a new run.")
            logger.exception("A research run failed.")

    def _collect(self, run: dict, plan: ResearchPlan, deadline: float) -> tuple[list[EvidencePassage], dict[str, str]]:
        key, workspace = run["id"], run["workspace_id"]
        tools = WorkspaceTools(self.store, workspace)
        corpus, vectors = tools.snapshot(include_vectors=run["strategy"] != "bm25")
        method = run["strategy"] if run["strategy"] in available_strategies(self.semantic, self.reranker) else "bm25"
        self._event(key, "Retriever", "started", "Searching current workspace sources.", strategy=method)
        new_vectors = self.semantic.embed_missing(corpus, vectors) if method != "bm25" else {}
        vectors.update(new_vectors)
        rankings = []
        for position, query in enumerate(plan.queries, 1):
            self._checkpoint(key, deadline)
            started = monotonic()
            result = retrieve(query, corpus, strategy=method, compare=True, semantic=self.semantic, vectors=vectors,
                              reranker=self.reranker)
            rankings.append(result.passages)
            self._event(key, "Retriever", "completed", "Finished evidence search.", search=position,
                        passages=len(result.passages), latency_ms=int((monotonic() - started) * 1000))
        items = {entry.id: entry for entry in corpus}
        merged: list[Candidate] = [items[entry] for entry in fuse_rankings(*rankings)]
        selected = select_passages(merged, compare=True)
        with self.store.connect(write=True) as conn:
            tools.require_access(conn)
            if new_vectors:
                knowledge.cache_vectors(conn, workspace, new_vectors)
            passages = knowledge.get_evidence(conn, workspace, selected)
            packet = self.context.pack(passages, "expanded")
            refs = {entry["id"]: entry["ref"] for entry in packet["entries"] if entry["included"]}
            included = [item for item in passages if item["id"] in refs]
            conn.executemany(
                "INSERT INTO research_evidence(run_id, chunk_id, reference, excerpt) VALUES (?, ?, ?, ?)",
                [(key, item["id"], refs[item["id"]], quotation(run["question"], item["body"])) for item in included],
            )
        return included, refs
