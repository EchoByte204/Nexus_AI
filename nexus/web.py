import ast
import asyncio
import json
import logging
import os
import re
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    analysis_agent,
    answer_evaluation,
    conversations,
    data_analysis,
    graph,
    knowledge,
    memory,
    python_sandbox,
)
from .documents import FORMAT_NAMES, MAX_UPLOAD, DocumentError, validate_name
from .evaluation import Dataset, compare_retrievers, run_benchmark
from .evidence_context import ContextAssembler, EvidenceSize, context_item
from .generation import AnswerProvider, ChatTurn, GenerationError, answer_question
from .ingestion import MAX_WAITING_FILES, Ingestion
from .model_gateway import ModelChoice, ModelGateway
from .reranking import PassageReranker, RetrievalUnavailable
from .research import Research, ResearchMode
from .semantic import (
    SearchResult,
    SemanticSearch,
    Strategy,
    adaptive_skipped,
    available_strategies,
    retrieve,
)
from .store import Store

STATIC = Path(__file__).with_name("static")
logger = logging.getLogger(__name__)
request_logger = logging.getLogger("uvicorn.error.request")


class WorkspaceInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class ConversationInput(BaseModel):
    title: str = Field(min_length=1, max_length=80)

    def clean_title(self) -> str:
        title = self.title.strip()
        if not title or any(ord(char) < 32 for char in title):
            raise HTTPException(422, "Enter a conversation title.")
        return title


class QuestionInput(BaseModel):
    question: str = Field(min_length=1, max_length=800)
    mode: Literal["answer", "compare"] = "answer"
    strategy: Strategy = "bm25"
    evidence_size: EvidenceSize = "standard"
    answer_format: Literal["evidence", "generated"] = "evidence"
    model: ModelChoice = "local"
    thread_id: str | None = Field(default=None, min_length=1, max_length=64)
    auto_route: bool = False


class SavedEvidenceInput(BaseModel):
    note: str | None = Field(default=None, max_length=600)

class ResearchInput(BaseModel):
    question: str = Field(min_length=2, max_length=800)
    mode: ResearchMode = "deep"
    model: ModelChoice = "local"
    strategy: Strategy = "adaptive"

class PythonInput(BaseModel):
    code: str = Field(min_length=1, max_length=12_000)
    source_id: str | None = Field(default=None, max_length=64)
    source_version: int | None = Field(default=None, ge=1)


class AnalysisQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=800)
    source_version: int = Field(ge=1)
    previous: analysis_agent.Plan | None = None
    previous_question: str = Field(default="", max_length=800)
    draft: bool = False
    model: ModelChoice = "local"


def create_app(database: Path | None = None, answer_provider: AnswerProvider | None = None) -> FastAPI:
    path = database or Path(os.environ.get("NEXUS_DB", ".nexus/nexus.sqlite3"))
    store = Store(path)
    semantic = SemanticSearch()
    reranker = PassageReranker()
    context_assembler = ContextAssembler.local()
    gateway = ModelGateway(store, answer_provider)
    research = Research(store, gateway, semantic, reranker, context_assembler)
    ingestion = Ingestion(store, gateway)
    answer_benchmark = Lock()

    @asynccontextmanager
    async def lifespan(_app):
        research.start()
        ingestion.start()
        try:
            yield
        finally:
            await run_in_threadpool(ingestion.stop)
            await run_in_threadpool(research.stop)

    app = FastAPI(title="NEXUS AI", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    def require_workspace(conn: sqlite3.Connection, workspace: str) -> None:
        if conn.execute(
            "SELECT 1 FROM workspaces WHERE id = ? AND owner_id = ?", (workspace, store.owner_id)
        ).fetchone() is None:
            raise HTTPException(404, "Workspace not found.")

    @app.middleware("http")
    async def browser_protection(request: Request, call_next):
        if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
            return JSONResponse({"detail": "NEXUS AI is available on this computer only."}, 403)
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host')}"
        if request.method not in {"GET", "HEAD", "OPTIONS"} and (
            (origin and origin != expected) or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"detail": "This request must come from the NEXUS AI page."}, 403)
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        started = perf_counter()
        response = await call_next(request)
        elapsed_ms = int((perf_counter() - started) * 1000)
        response.headers["X-Request-ID"] = request_id
        if request.method not in {"GET", "HEAD"} or response.status_code >= 400 or elapsed_ms >= 200:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            request_logger.info(
                "request_id=%s method=%s route=%s status=%d latency_ms=%d",
                request_id, request.method, route, response.status_code, elapsed_ms,
            )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = (
            "no-cache" if request.url.path.startswith("/static/") else "no-store"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request: Request, error: RequestValidationError):
        fields = ", ".join(dict.fromkeys(str(issue["loc"][-1]) for issue in error.errors()))
        return JSONResponse({"detail": f"Check the value for {fields}."}, 422)

    @app.exception_handler(RetrievalUnavailable)
    async def unavailable(_request: Request, error: RetrievalUnavailable):
        return JSONResponse({"detail": str(error)}, 503)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/evaluation", include_in_schema=False)
    def evaluation_page():
        return FileResponse(STATIC / "evaluation.html")

    @app.post("/api/evaluation/runs")
    def evaluate(strategy: Strategy = "bm25", dataset: Dataset = "development"):
        return run_benchmark(strategy, semantic, reranker, dataset)

    @app.post("/api/evaluation/comparison")
    def evaluate_comparison(dataset: Dataset = "development"):
        return compare_retrievers(semantic, reranker, dataset)

    @app.post("/api/evaluation/answers")
    def evaluate_grounded_answers(model: ModelChoice = "local"):
        with store.connect() as conn:
            owner = conn.execute(
                "SELECT id FROM workspaces WHERE owner_id = ? ORDER BY created, rowid LIMIT 1", (store.owner_id,),
            ).fetchone()
        if owner is None:
            raise HTTPException(409, "Create a workspace before running an answer benchmark.")
        try:
            provider = gateway.provider(model, owner["id"], "nexus_answer_evaluation")
        except GenerationError as error:
            raise HTTPException(503, str(error)) from None
        if not provider.ready():
            raise HTTPException(503, "The selected model is unavailable.")
        if not answer_benchmark.acquire(blocking=False):
            raise HTTPException(409, "An answer benchmark is already running.")
        try:
            return answer_evaluation.benchmark(provider, reranker)
        finally:
            answer_benchmark.release()

    @app.get("/api/retrieval")
    def retrieval_settings():
        return available_strategies(semantic, reranker)

    @app.get("/api/generation")
    def generation_settings():
        return gateway.settings()

    @app.get("/api/settings")
    def runtime_settings():
        return {
            "generation": gateway.settings(),
            "retrieval": available_strategies(semantic, reranker),
            "python_configured": python_sandbox.configured(),
            "limits": {
                "sources": knowledge.MAX_SOURCES, "passages": knowledge.MAX_WORKSPACE_CHUNKS,
                "original_bytes": knowledge.MAX_WORKSPACE_BYTES, "file_bytes": MAX_UPLOAD,
                "queued_uploads": MAX_WAITING_FILES, "dataset_bytes": data_analysis.MAX_ANALYSIS_BYTES,
                "dataset_rows": data_analysis.MAX_ROWS, "dataset_columns": data_analysis.MAX_COLUMNS,
                "python_bytes": python_sandbox.MAX_INPUT, "python_seconds": python_sandbox.EXECUTION_SECONDS,
            },
        }

    @app.get("/api/health")
    def health():
        with store.connect() as conn:
            conn.execute("SELECT owner_id FROM local_profile").fetchone()
        return {"status": "ok"}

    @app.get("/api/workspaces")
    def workspaces():
        with store.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT id, name FROM workspaces WHERE owner_id = ? ORDER BY created, rowid",
                (store.owner_id,),
            )]

    @app.post("/api/workspaces", status_code=201)
    def create_workspace(form: WorkspaceInput):
        name = form.name.strip()
        if not name or any(ord(char) < 32 for char in name):
            raise HTTPException(422, "Enter a valid workspace name.")
        workspace = uuid.uuid4().hex
        with store.connect(write=True) as conn:
            conn.execute(
                "INSERT INTO workspaces(id, owner_id, name) VALUES (?, ?, ?)",
                (workspace, store.owner_id, name),
            )
            conn.execute(
                "INSERT INTO conversations(id, workspace_id, title, is_default) VALUES (?, ?, 'Main conversation', 1)",
                (workspace, workspace),
            )
        return {"id": workspace, "name": name}

    @app.get("/api/workspaces/{workspace}/research")
    def research_runs(workspace: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        return research.list_runs(workspace)

    @app.post("/api/workspaces/{workspace}/research", status_code=202)
    def start_research(workspace: str, form: ResearchInput):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        question = form.question.strip()
        if len(question) < 2:
            raise HTTPException(422, "Enter a research question.")
        if form.model != "local" and not gateway.hosted_available:
            raise HTTPException(503, "The selected OpenAI model is unavailable.")
        run = research.enqueue(workspace, question, form.mode, form.model, form.strategy)
        if run is None:
            raise HTTPException(429, "This workspace has too many active research runs.")
        return {"id": run, "status": "queued"}

    @app.get("/api/workspaces/{workspace}/research/{run}")
    def research_detail(workspace: str, run: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        detail = research.get(workspace, run)
        if detail is None:
            raise HTTPException(404, "Research run not found.")
        return detail

    @app.post("/api/workspaces/{workspace}/research/{run}/cancel")
    def cancel_research(workspace: str, run: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        if not research.cancel(workspace, run):
            raise HTTPException(404, "Research run not found.")
        return research.get(workspace, run)

    @app.delete("/api/workspaces/{workspace}/research/{run}", status_code=204)
    def delete_research(workspace: str, run: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        result = research.delete(workspace, run)
        if result == "missing":
            raise HTTPException(404, "Research run not found.")
        if result == "active":
            raise HTTPException(409, "Cancel this run or wait for it to finish before deleting it.")

    @app.get("/api/workspaces/{workspace}/sources")
    def sources(workspace: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            return knowledge.list_documents(conn, workspace)

    def analysis_source(conn: sqlite3.Connection, workspace: str, source: str) -> sqlite3.Row:
        item = conn.execute(
            f"""SELECT s.name, v.version, v.original FROM sources s JOIN versions v ON v.source_id = s.id
                WHERE s.workspace_id = ? AND s.id = ? AND {knowledge.LATEST}""",
            (workspace, source),
        ).fetchone()
        if item is None or not data_analysis.supported(item["name"]):
            raise HTTPException(404, "Analysis source not found.")
        return item

    @app.get("/api/workspaces/{workspace}/analysis")
    def analysis_sources(workspace: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            items = knowledge.list_documents(conn, workspace)
        return {"sources": [item for item in items if data_analysis.supported(item["name"])],
                "python_configured": python_sandbox.configured()}

    @app.get("/api/workspaces/{workspace}/analysis/{source}")
    def analyze_source(workspace: str, source: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            item = analysis_source(conn, workspace, source)
        try:
            return {"name": item["name"], "version": item["version"], **data_analysis.inspect(item["name"], item["original"])}
        except (data_analysis.AnalysisError, UnicodeDecodeError) as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/workspaces/{workspace}/analysis/python")
    def execute_python(workspace: str, form: PythonInput):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            source = analysis_source(conn, workspace, form.source_id) if form.source_id else None
        if source and not source["name"].lower().endswith((".csv", ".json")):
            raise HTTPException(422, "Choose a CSV or JSON dataset for Python input.")
        if form.source_version is not None and (not source or source["version"] != form.source_version):
            raise HTTPException(409, "The dataset changed. Reload it before running this code.")
        try:
            columns, rows = data_analysis.table(source["name"], source["original"]) if source else ([], [])
            return python_sandbox.run(form.code, columns, rows)
        except (data_analysis.AnalysisError, UnicodeDecodeError) as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/workspaces/{workspace}/analysis/{source}/chat")
    def chat_about_dataset(workspace: str, source: str, form: AnalysisQuestion):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            item = analysis_source(conn, workspace, source)
        if item["version"] != form.source_version:
            raise HTTPException(409, "The dataset changed. Reload it before asking another question.")
        if not item["name"].lower().endswith((".csv", ".json")):
            raise HTTPException(422, "Select a CSV or JSON dataset to ask questions about its records.")
        question = form.question.strip()
        if not question:
            raise HTTPException(422, "Enter a question about the dataset.")
        try:
            columns, rows = data_analysis.table(item["name"], item["original"])
            plan = None if form.draft else analysis_agent.interpret(question, columns, form.previous)
            if plan:
                return {"plan": plan.model_dump(), "result": analysis_agent.analyze(plan, columns, rows)}
        except (data_analysis.AnalysisError, UnicodeDecodeError) as error:
            raise HTTPException(422, str(error)) from None
        payload = {
            "question": question, "previous_question": form.previous_question,
            "columns": [column[:120] for column in columns[:30]], "column_count": len(columns),
            "record_count": len(rows),
        }
        try:
            if form.model == "local" or not form.draft:
                reply = getattr(gateway.local, "structured_reply", None)
                if reply is None:
                    raise GenerationError("The local model does not support Python drafts.")
                content = reply(analysis_agent.DRAFT_SYSTEM, payload, analysis_agent.Draft.model_json_schema())
            else:
                schema = {
                    "type": "object", "additionalProperties": False, "required": ["code", "method"],
                    "properties": {"code": {"type": "string"}, "method": {"type": "string"}},
                }
                inference = gateway.structured(
                    workspace, "nexus_analysis_draft", analysis_agent.DRAFT_SYSTEM, payload, schema,
                )
                if inference.status != "succeeded":
                    raise GenerationError("The selected model did not produce a complete draft.")
                content = inference.content
            draft = analysis_agent.Draft.model_validate_json(content)
            if not draft.code:
                raise HTTPException(422, "Ask a question about the selected dataset and its columns.")
            ast.parse(draft.code)
            return {"draft": draft.model_dump(), "source_version": item["version"]}
        except GenerationError as error:
            raise HTTPException(503, str(error)) from None
        except (ValidationError, SyntaxError, RecursionError) as error:
            raise HTTPException(422, "The model returned an unusable Python draft. Try a more specific question.") from error

    @app.get("/api/workspaces/{workspace}/graph")
    def graph_nodes(
        workspace: str, q: str = Query("", max_length=120), kind: graph.Kind = "all",
        offset: int = Query(0, ge=0, le=100_000),
    ):
        graph.backfill(store, workspace)
        with store.connect() as conn:
            require_workspace(conn, workspace)
            return graph.nodes(conn, workspace, q, kind, offset)

    @app.get("/api/workspaces/{workspace}/graph/evidence")
    def graph_evidence(
        workspace: str, left: str = Query(max_length=130), predicate: str = Query(max_length=30),
        right: str = Query(max_length=130), offset: int = Query(0, ge=0, le=100_000),
    ):
        graph.backfill(store, workspace)
        with store.connect() as conn:
            require_workspace(conn, workspace)
            result = graph.evidence(conn, workspace, left, predicate, right, offset)
            if not result["evidence"] and not offset:
                raise HTTPException(404, "This connection is no longer in the graph.")
            return result

    @app.get("/api/workspaces/{workspace}/graph/{node}")
    def graph_neighbors(workspace: str, node: str, offset: int = Query(0, ge=0, le=100_000)):
        graph.backfill(store, workspace)
        with store.connect() as conn:
            require_workspace(conn, workspace)
            result = graph.neighbors(conn, workspace, node, offset)
            if result is None:
                raise HTTPException(404, "This node is no longer in the graph.")
            return result

    def receive_file(workspace: str, name: str, original: bytes, use_vision: bool = False) -> dict:
        try:
            prepared = ingestion.prepare(workspace, name, original, use_vision)
        except DocumentError as error:
            raise HTTPException(422, str(error)) from error
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            return ingestion.publish(conn, workspace, name, original, use_vision, prepared)

    async def upload_body(workspace: str, request: Request) -> tuple[str, bytes]:
        def check_workspace():
            with store.connect() as conn:
                require_workspace(conn, workspace)

        await run_in_threadpool(check_workspace)
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Upload a file using the workspace uploader.")
        try:
            name = validate_name(unquote(request.headers.get("x-file-name", ""), errors="strict"))
        except (DocumentError, UnicodeDecodeError) as error:
            raise HTTPException(422, f"Use a valid {FORMAT_NAMES} filename.") from error
        data = bytearray()
        async for block in request.stream():
            if len(data) + len(block) > MAX_UPLOAD:
                raise HTTPException(413, "Files may be up to 12 MiB.")
            data.extend(block)
        return name, bytes(data)

    @app.put("/api/workspaces/{workspace}/sources")
    async def upload(workspace: str, request: Request, vision: bool = False):
        name, data = await upload_body(workspace, request)
        return await run_in_threadpool(receive_file, workspace, name, data, vision)

    @app.post("/api/workspaces/{workspace}/ingestion", status_code=202)
    async def queue_upload(workspace: str, request: Request, vision: bool = False):
        name, data = await upload_body(workspace, request)
        job = await run_in_threadpool(ingestion.enqueue, workspace, name, data, vision)
        return {"id": job}

    @app.get("/api/workspaces/{workspace}/ingestion")
    def upload_history(workspace: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        return ingestion.report(workspace)

    @app.get("/api/workspaces/{workspace}/ingestion/{job}")
    def upload_status(workspace: str, job: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        report = ingestion.report(workspace, job)
        if report is None:
            raise HTTPException(404, "Upload not found.")
        return report

    @app.post("/api/workspaces/{workspace}/ingestion/{job}/{action}", status_code=204)
    def upload_action(workspace: str, job: str, action: Literal["cancel", "retry", "dismiss"]):
        with store.connect() as conn:
            require_workspace(conn, workspace)
        actions = {"cancel": ingestion.cancel, "retry": ingestion.retry, "dismiss": ingestion.dismiss}
        actions[action](workspace, job)

    @app.delete("/api/workspaces/{workspace}/sources/{source}", status_code=204)
    def delete_source(workspace: str, source: str):
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            result = conn.execute(
                "DELETE FROM sources WHERE workspace_id = ? AND id = ?", (workspace, source)
            )
            if not result.rowcount:
                raise HTTPException(404, "Source not found.")

    @app.get("/api/workspaces/{workspace}/sources/{source}/versions/{version}")
    def download(workspace: str, source: str, version: int):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            row = conn.execute(
                """SELECT s.name, v.original FROM versions v JOIN sources s ON s.id = v.source_id
                   WHERE s.workspace_id = ? AND s.id = ? AND v.version = ?""",
                (workspace, source, version),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Source version not found.")
        fallback = re.sub(r"[^\w. -]", "_", row["name"], flags=re.ASCII)
        encoded = quote(row["name"], safe="")
        return Response(
            row["original"], media_type="application/octet-stream",
            headers={"Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"},
        )

    @app.get("/api/workspaces/{workspace}/evidence/{chunk}")
    def evidence(workspace: str, chunk: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            found = knowledge.get_evidence(conn, workspace, [chunk])
            if not found:
                raise HTTPException(404, "Evidence not found.")
            return found[0]

    @app.get("/api/workspaces/{workspace}/saved-evidence")
    def saved_evidence(workspace: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            return memory.list_saved(conn, workspace)

    @app.put("/api/workspaces/{workspace}/saved-evidence/{chunk}")
    def save_evidence(workspace: str, chunk: str, form: SavedEvidenceInput):
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            return memory.save_passage(conn, workspace, chunk, form.note.strip() if form.note is not None else None)

    @app.delete("/api/workspaces/{workspace}/saved-evidence/{chunk}", status_code=204)
    def remove_saved_evidence(workspace: str, chunk: str):
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            memory.remove_passage(conn, workspace, chunk)

    @app.get("/api/workspaces/{workspace}/conversations")
    def conversation_list(workspace: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            return conversations.list_threads(conn, workspace)

    @app.post("/api/workspaces/{workspace}/conversations", status_code=201)
    def create_conversation(workspace: str, form: ConversationInput):
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            return conversations.create_thread(conn, workspace, form.clean_title())

    @app.patch("/api/workspaces/{workspace}/conversations/{thread}")
    def rename_conversation(workspace: str, thread: str, form: ConversationInput):
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            row = conversations.require_thread(conn, workspace, thread)
            title = form.clean_title()
            conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND workspace_id = ?", (title, thread, workspace))
            return dict(row) | {"title": title}

    @app.delete("/api/workspaces/{workspace}/conversations/{thread}", status_code=204)
    def delete_conversation(workspace: str, thread: str):
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            row = conversations.require_thread(conn, workspace, thread)
            if row["is_default"]:
                raise HTTPException(409, "The main conversation cannot be deleted.")
            conn.execute("DELETE FROM conversations WHERE id = ? AND workspace_id = ?", (thread, workspace))

    @app.get("/api/workspaces/{workspace}/conversation")
    def conversation(workspace: str, thread: str | None = None):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            current = conversations.require_thread(conn, workspace, thread)
            return knowledge.history(conn, workspace, current["id"])

    @app.get("/api/workspaces/{workspace}/conversations/{thread}/recap")
    def conversation_recap(workspace: str, thread: str):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            current = conversations.require_thread(conn, workspace, thread)
            return memory.recap(conn, workspace, current["id"])

    @app.get("/api/workspaces/{workspace}/conversation/{exchange}/evidence-context")
    def evidence_context(workspace: str, exchange: int):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            return knowledge.describe_context(conn, workspace, exchange)

    def reply_in_chat(
        workspace: str, thread: str, question: str, history: list[ChatTurn],
        choice: ModelChoice, progress: Callable[[str], None], *, social: str | None = None,
    ) -> dict:
        model = None
        if social is None:
            progress("chatting")
            try:
                provider = gateway.provider(choice, workspace, "nexus_chat")
                reply = provider.chat(question, history)
                model = provider.model_label
            except GenerationError as error:
                raise HTTPException(503, str(error)) from None
        else:
            reply = social
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            conversations.require_thread(conn, workspace, thread)
            return knowledge.record_chat(conn, workspace, thread, question, reply, model)

    def execute_question(workspace: str, form: QuestionInput, progress: Callable[[str], None]):
        question = form.question.strip()
        if not question:
            raise HTTPException(422, "Enter a question.")
        social = conversations.social_reply(question) if form.auto_route else None
        follow_up = form.auto_route and bool(conversations.CHAT_FOLLOW_UP.fullmatch(question))
        with store.connect() as conn:
            require_workspace(conn, workspace)
            thread = conversations.require_thread(conn, workspace, form.thread_id)["id"]
            chat_history, latest = knowledge.recent_chat(conn, workspace, thread) if form.auto_route else ([], None)
            explicit_source = form.mode == "compare" or bool(conversations.SOURCE_REQUEST.search(question))
            chat_continuation = latest == "chat" and not explicit_source and (
                follow_up or conversations.needs_reference(question)
            )
            candidates = [] if social or chat_continuation else knowledge.search_inputs(conn, workspace)
            focus = None if latest == "chat" or social else conversations.focus_for(
                conn, thread, question, {candidate.id for candidate in candidates}, continuation=follow_up,
            )
            vectors = knowledge.cached_vectors(conn, workspace) if candidates and form.strategy != "bm25" else {}
        if social or chat_continuation:
            return reply_in_chat(workspace, thread, question, chat_history, form.model, progress, social=social)
        source_follow_up = (focus is not None and not focus.pivot) or (
            latest == "source" and (follow_up or conversations.needs_reference(question))
        )
        general_allowed = form.auto_route and not (explicit_source or source_follow_up)
        if general_allowed and not candidates:
            return reply_in_chat(workspace, thread, question, chat_history, form.model, progress)
        progress("retrieving")
        new_vectors = {}
        missing_reference = focus is None and conversations.needs_reference(question)
        if form.strategy != "bm25" and not missing_reference:
            if form.strategy not in available_strategies(semantic, reranker):
                raise RetrievalUnavailable("Install the local model required for this retrieval method.")
            new_vectors = semantic.embed_missing(candidates, vectors)
            vectors.update(new_vectors)
        if missing_reference:
            result = adaptive_skipped("needs_context") if form.strategy == "adaptive" else SearchResult([])
        else:
            previous = focus.hint if focus and (form.strategy != "adaptive" or not focus.pivot) else ""
            result = retrieve(
                question, candidates, strategy=form.strategy, compare=form.mode == "compare",
                previous=previous, semantic=semantic, vectors=vectors, reranker=reranker,
            )
        cites = result.passages
        if not cites and focus and not focus.pivot and form.strategy != "adaptive":
            cites = list(focus.evidence[:6 if form.mode == "compare" else 3])
        if general_allowed and not cites:
            return reply_in_chat(workspace, thread, question, chat_history, form.model, progress)
        if form.answer_format == "generated":
            try:
                provider = gateway.provider(form.model, workspace, "nexus_answer")
            except GenerationError as error:
                raise HTTPException(503, str(error)) from None
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            conversations.require_thread(conn, workspace, thread)
            if new_vectors:
                knowledge.cache_vectors(conn, workspace, new_vectors)
            exchange = knowledge.record_exchange(
                conn, workspace, question, form.mode, form.strategy, cites, context_assembler, form.evidence_size,
                thread=thread, follow_up_to=focus.exchange_id if focus else None, adaptive=result.adaptive,
            )
        if form.answer_format == "evidence":
            return exchange
        evidence = [context_item(item["ref"], item) for item in exchange["evidence"]]
        progress("verifying")
        answer = answer_question(
            provider, question, evidence, reranker.score if reranker.available else None,
            context_hint=focus.hint if focus and exchange["follow_up_to"] is not None else None,
        )
        with store.connect(write=True) as conn:
            require_workspace(conn, workspace)
            return knowledge.save_generated(conn, workspace, exchange["id"], answer, provider.model_label)

    @app.post("/api/workspaces/{workspace}/conversation", status_code=201)
    def ask_question(workspace: str, form: QuestionInput):
        return execute_question(workspace, form, lambda _phase: None)

    @app.post("/api/workspaces/{workspace}/conversation/stream")
    async def stream_question(workspace: str, form: QuestionInput):
        with store.connect() as conn:
            require_workspace(conn, workspace)
            conversations.require_thread(conn, workspace, form.thread_id)

        async def events():
            queue: asyncio.Queue[dict] = asyncio.Queue()
            loop = asyncio.get_running_loop()
            stopped = False

            def phase(value: str):
                if not stopped:
                    loop.call_soon_threadsafe(queue.put_nowait, {"type": "phase", "phase": value})

            async def run():
                try:
                    exchange = await run_in_threadpool(execute_question, workspace, form, phase)
                    if stopped:
                        return
                    generated = exchange.get("generated")
                    if generated and generated["status"] == "answered":
                        for claim in generated["claims"]:
                            queue.put_nowait({"type": "claim", "text": claim["text"]})
                    queue.put_nowait({"type": "done", "exchange": exchange})
                except HTTPException as error:
                    queue.put_nowait({"type": "error", "detail": error.detail})
                except RetrievalUnavailable as error:
                    queue.put_nowait({"type": "error", "detail": str(error)})
                except Exception:
                    logger.exception("A streamed conversation request failed.")
                    queue.put_nowait({"type": "error", "detail": "The answer could not be completed."})

            worker = asyncio.create_task(run())
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 10)
                    except TimeoutError:
                        event = {"type": "heartbeat"}
                    yield json.dumps(event, ensure_ascii=False) + "\n"
                    if event["type"] in {"error", "done"}:
                        break
            finally:
                stopped = True
                if worker.done():
                    worker.result()

        return StreamingResponse(events(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

    return app


def main():
    import uvicorn

    uvicorn.run("nexus.web:create_app", factory=True, host="127.0.0.1", port=8765,
                proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
