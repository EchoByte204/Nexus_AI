import io
import json
import sqlite3
from contextlib import closing
from threading import Event
from time import monotonic, sleep
from urllib.parse import quote
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)

from nexus import model_gateway, python_sandbox
from nexus.evidence_context import ContextAssembler
from nexus.generation import Completion, answer_question
from nexus.ingestion import Ingestion
from nexus.reranking import PassageReranker
from nexus.research import Research
from nexus.retrieval import quotation
from nexus.semantic import SemanticSearch
from nexus.store import SCHEMA
from nexus.web import create_app

ORIGIN = "http://localhost"
LOCAL_PEER = ("127.0.0.1", 50000)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "workspace.sqlite3"), base_url=ORIGIN, client=LOCAL_PEER) as service:
        yield service


def workspace_home(client):
    return f"/api/workspaces/{client.get('/api/workspaces').json()[0]['id']}"


def test_evaluation_uses_fixed_passages_and_reports_misses(client):
    home = workspace_home(client)
    private_text = b"The Meadow battery controller was provided by private supplier X."
    assert upload(client, home, "private.txt", private_text).status_code == 200
    result = client.post("/api/evaluation/runs")
    assert result.status_code == 200
    assert private_text not in result.content
    run = result.json()
    assert run["dataset"]["questions"] == len(run["cases"]) == 18
    assert len(run["dataset"]["sha256"]) == 64
    cases = {case["id"]: case for case in run["cases"]}
    assert cases["q01"]["retrieved"][0]["id"] == "p02"
    assert cases["q08"]["outcome"] == "miss"
    assert cases["q15"]["outcome"] == "correct_abstention"
    assert cases["q18"]["outcome"] == "false_positive"
    assert run["metrics"]["answerable_questions"] == 14
    assert run["metrics"]["correct_abstentions"] == 2
    assert run["metrics"]["recall_at_3"] == pytest.approx(8 / 14)
    again = client.post("/api/evaluation/runs").json()
    assert again["dataset"] == run["dataset"]
    assert [case["retrieved"] for case in again["cases"]] == [case["retrieved"] for case in run["cases"]]


def test_keyword_still_works_without_semantic_model(client, monkeypatch):
    monkeypatch.setattr(SemanticSearch, "available", property(lambda _self: False))
    assert set(client.get("/api/retrieval").json()) == {"bm25"}
    comparison = client.post("/api/evaluation/comparison").json()
    assert [run["retriever"]["id"] for run in comparison["runs"]] == ["bm25"]
    home = workspace_home(client)
    response = client.post(f"{home}/conversation", json={"question": "Where?", "strategy": "dense"})
    assert response.status_code == 503


def test_semantic_comparison_and_versioned_workspace_retrieval(client):
    if not SemanticSearch().available:
        pytest.skip("The optional semantic model is not installed.")

    runs = client.post("/api/evaluation/comparison").json()["runs"]
    methods = ["bm25", "dense", "hybrid"]
    reranker_available = PassageReranker().available
    if reranker_available:
        methods.extend(("reranked", "adaptive"))
    assert [run["retriever"]["id"] for run in runs] == methods
    assert len({run["dataset"]["sha256"] for run in runs}) == 1
    assert [run["cases"][6]["outcome"] for run in runs[:3]] == ["miss", "complete", "complete"]
    if reranker_available:
        validated = client.post("/api/evaluation/comparison?dataset=validation").json()["runs"]
        reranked, adaptive = validated[-2:]
        assert reranked["dataset"]["split"] == "validation"
        assert reranked["dataset"]["sha256"] != runs[-1]["dataset"]["sha256"]
        assert reranked["retriever"]["reranker_limit"] == 12
        assert reranked["cases"][-1]["outcome"] == "correct_abstention"
        assert adaptive["retriever"]["maximum_searches"] == 2
        assert all(case["adaptive"]["passes"] in (1, 2) for case in adaptive["cases"])
        assert adaptive["metrics"]["second_searches"] == sum(case["adaptive"]["passes"] == 2 for case in adaptive["cases"])

    home = workspace_home(client)
    access = b"Guest accounts expire after 14 days. An archive administrator may issue a renewal."
    upload(client, home, "access.txt", access)
    query = {"question": "How long can temporary users keep their archive login?", "strategy": "dense"}
    result = client.post(f"{home}/conversation", json=query).json()
    assert result["strategy"] == "dense"
    assert "14 days" in result["evidence"][0]["body"]
    upload(client, home, "access.txt", access.replace(b"14 days", b"21 days"))
    result = client.post(f"{home}/conversation", json=query | {"strategy": "hybrid"}).json()
    assert result["strategy"] == "hybrid"
    assert "21 days" in result["evidence"][0]["body"]
    another = client.post("/api/workspaces", json={"name": "Another workspace"}).json()["id"]
    assert not client.post(f"/api/workspaces/{another}/conversation", json=query).json()["evidence"]
    recorded = client.get(f"{home}/conversation").json()
    assert [item["strategy"] for item in recorded] == ["dense", "hybrid"]
    assert recorded[0]["evidence"][0]["version"] == 1
    if reranker_available:
        result = client.post(f"{home}/conversation", json={
            "question": "When do guest accounts expire?", "strategy": "reranked",
        }).json()
        assert result["strategy"] == "reranked"
        assert "21 days" in result["evidence"][0]["body"]


def test_adaptive_retry_verifies_new_passages_and_records_conversation_context(client, monkeypatch):
    question = "What is the counterweight reset code?"
    rewrite = "counterweight reset code"
    answer = "Service mnemonic is 441."
    unsupported = "When does it expire?"
    dense_queries = []
    checked = []

    def dense(_self, query, corpus, _vectors, *, minimum):
        dense_queries.append(query)
        candidates = [item.id for item in corpus if item.body != answer]
        if query == rewrite:
            candidates = [item.id for item in corpus if item.body == answer] + candidates
        return candidates

    def relevance(_self, query, candidates):
        checked.append((query, [item.id for item in candidates]))
        return [
            8.0 if item.body == answer and query in (question, "What is the service mnemonic?") else -4.0
            for item in candidates
        ]

    monkeypatch.setattr(SemanticSearch, "available", property(lambda _self: True))
    monkeypatch.setattr(PassageReranker, "available", property(lambda _self: True))
    monkeypatch.setattr(
        SemanticSearch, "embed_missing",
        lambda _self, corpus, vectors: {item.id: b"vector" for item in corpus if item.id not in vectors},
    )
    monkeypatch.setattr(SemanticSearch, "rank", dense)
    monkeypatch.setattr(PassageReranker, "score", relevance)
    home = workspace_home(client)
    source = upload(client, home, "operations.txt", answer.encode()).json()["id"]
    for index in range(12):
        upload(client, home, f"inventory-{index}.txt", f"Container {index} holds packing foam.".encode())

    path = f"{home}/conversation"
    response = client.post(path, json={"question": question, "strategy": "adaptive"})
    assert response.status_code == 201
    result = response.json()
    assert [item["source_id"] for item in result["evidence"]] == [source]
    trace = result["context"]["adaptive"]
    assert trace == {
        "passes": 2, "reason": "no_match", "used_context": False,
        "rewrite": rewrite, "new_candidates": 1, "retry_failed": False,
    }
    assert dense_queries == [question, rewrite]
    assert [query for query, _ in checked] == [question, question]
    assert len(checked[0][1]) == 12 and set(checked[0][1]).isdisjoint(checked[1][1])
    inspector = client.get(f"{path}/{result['id']}/evidence-context").json()
    assert inspector["adaptive"] == trace
    assert client.get(path).json()[-1]["context"]["adaptive"] == trace

    rejected = client.post(path, json={"question": unsupported, "strategy": "adaptive"}).json()
    assert rejected["follow_up_to"] == result["id"]
    assert rejected["context"]["adaptive"]["used_context"]
    assert not rejected["evidence"]
    assert any(query.startswith(unsupported) and question in query for query in dense_queries)
    thread = client.post(f"{home}/conversations", json={"title": "Separate"}).json()["id"]
    requests = len(dense_queries)
    missing = client.post(path, json={
        "question": unsupported, "strategy": "adaptive", "thread_id": thread,
    }).json()
    assert missing["context"]["adaptive"]["passes"] == 0
    assert missing["context"]["adaptive"]["reason"] == "needs_context"
    assert len(dense_queries) == requests
    direct = client.post(path, json={
        "question": "What is the service mnemonic?", "strategy": "adaptive",
    }).json()
    assert direct["context"]["adaptive"]["passes"] == 1
    assert direct["evidence"][0]["source_id"] == source


def upload(client, workspace, name, data):
    return client.put(
        f"{workspace}/sources",
        headers={"Content-Type": "application/octet-stream", "X-File-Name": quote(name)},
        content=data,
    )


def ask(client, workspace, question, mode="answer"):
    response = client.post(f"{workspace}/conversation", json={"question": question, "mode": mode})
    assert response.status_code == 201, response.text
    return response.json()


def test_graph_groups_directional_edges_with_exact_current_version_evidence(client):
    home = workspace_home(client)
    supplier = b"Acme Labs supplied the Meadow battery controller."
    passive = b"The Meadow Battery Controller was provided by Acme Labs."
    first = upload(
        client, home, "equipment.txt",
        "🚦 Audit notes\n".encode() + supplier + b"\nThe Meadow battery controller uses the Quartz sensor.",
    ).json()
    second = upload(
        client, home, "audit.txt",
        passive + b"\nAcme Labs did not manufacture the Quartz sensor. Acme Labs might operate Test Station.",
    ).json()
    url = f"{home}/graph"
    reply = client.get(url, params={"q": "MEADOW BATTERY controller", "kind": "entity"})
    assert reply.status_code == 200
    meadow, = reply.json()["nodes"]
    assert meadow["label"].casefold() == "meadow battery controller"
    details = client.get(f"{url}/{meadow['id']}").json()
    supply, = [item for item in details["connections"] if item["predicate"] == "supplied"]
    assert supply["id"] == supply["left_id"] and supply["right_id"] == meadow["id"]
    assert (supply["label"], supply["support"]) == ("Acme Labs", 2)
    assert any(item["predicate"] == "uses" and item["left_id"] == meadow["id"] for item in details["connections"])
    acme = client.get(f"{url}/{supply['id']}").json()
    assert {item["predicate"] for item in acme["connections"]} == {"supplied", "mentions"}
    parameters = {field: supply[f"{field}_id"] for field in ("left", "right")} | {"predicate": "supplied"}
    support = client.get(f"{url}/evidence", params=parameters).json()["evidence"]
    assert {item["quote"].encode() for item in support} == {supplier, passive}
    assert {item["version"] for item in support} == {1}
    assert {item["source_id"] for item in support} == {first["id"], second["id"]}
    for item in support:
        passage = client.get(f"{home}/evidence/{item['chunk_id']}").json()
        assert item["quote"] in passage["body"]
        assert item["location"] == passage["location"]

    other = client.post("/api/workspaces", json={"name": "Another project"}).json()["id"]
    other_graph = f"/api/workspaces/{other}/graph"
    assert not client.get(other_graph).json()["nodes"]
    assert client.get(f"{other_graph}/{meadow['id']}").status_code == 404
    assert client.get(f"{other_graph}/evidence", params=parameters).status_code == 404

    upload(client, home, "equipment.txt", b"Northwind Systems supplied the Meadow battery controller.")
    remaining, = client.get(f"{url}/evidence", params=parameters).json()["evidence"]
    assert remaining["source_id"] == second["id"]
    assert client.delete(f"{home}/sources/{second['id']}").status_code == 204
    assert client.get(f"{url}/evidence", params=parameters).status_code == 404
    assert client.get(f"{url}/{supply['id']}").status_code == 404
    current = client.get(f"{url}/{meadow['id']}").json()["connections"]
    assert any(item["label"] == "Northwind Systems" for item in current)
    documents = client.get(url, params={"kind": "document"}).json()["nodes"]
    assert [document["id"] for document in documents] == [f"d:{first['id']}"]
    original = client.get(f"{home}/sources/{first['id']}/versions/1")
    assert original.status_code == 200 and supplier in original.content


def test_graph_backfills_only_latest_existing_documents(client, tmp_path):
    home = workspace_home(client)
    upload(client, home, "ledger.txt", b"Old Supplier supplied the Atlas motor.")
    upload(client, home, "ledger.txt", b"New Supplier supplied the Atlas motor.")
    with closing(sqlite3.connect(tmp_path / "workspace.sqlite3")) as db:
        db.execute("DELETE FROM graph_links")
        db.execute("DELETE FROM graph_index")
        db.commit()

    graph_url = f"{home}/graph"
    response = client.get(graph_url)
    assert response.status_code == 200
    assert {item["label"] for item in response.json()["nodes"]} == {"New Supplier", "Atlas motor", "ledger.txt"}
    assert client.get(graph_url).json() == response.json()
    with closing(sqlite3.connect(tmp_path / "workspace.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM graph_index").fetchone()[0] == 1


def test_hosted_model_is_opt_in_and_accounts_for_bounded_usage(tmp_path, monkeypatch):
    requests = []
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    monkeypatch.setenv("NEXUS_OPENAI_BUDGET_USD", "0.20")
    monkeypatch.setattr(model_gateway.LocalLlama, "ready", lambda _self: False)

    def respond(_key, payload, _timeout):
        request = json.loads(payload)
        requests.append(request)
        body = json.loads(request["input"][1]["content"])
        quote = "The fictional archive opens at 09:30 on Mondays."
        if request["text"]["format"]["name"] == "nexus_chat":
            assert body == {"recent_conversation": [], "latest_question": "What is gravity?"}
            output = {"reply": "Gravity is an attraction between objects with mass."}
        else:
            assert any(quote in item["text"] for item in body["evidence"])
            output = {"claims": [{"text": quote, "quote": quote, "ref": body["evidence"][0]["ref"]}]}
        return {"status": "completed", "usage": {"input_tokens": 300, "output_tokens": 60},
                "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(output)}]}]}

    monkeypatch.setattr(model_gateway, "_request", respond)
    with TestClient(create_app(tmp_path / "gateway.sqlite3"), base_url=ORIGIN, client=LOCAL_PEER) as service:
        home = workspace_home(service)
        upload(service, home, "policy.txt", b"The fictional archive opens at 09:30 on Mondays.")
        settings = service.get("/api/generation").json()
        assert settings["models"]["local"]["available"] is False
        assert set(settings["models"]) == {"local", "openai-sol"}
        assert "test-secret" not in json.dumps(settings)
        question = {"question": "When does the fictional archive open on Mondays?"}
        assert service.post(f"{home}/conversation", json=question).status_code == 201
        assert requests == []
        reply = service.post(f"{home}/conversation/stream", json=question | {
            "answer_format": "generated", "model": "openai-sol",
        })
        events = [json.loads(line) for line in reply.text.splitlines()]
        assert [item["type"] for item in events] == ["phase", "phase", "claim", "done"]
        hosted = events[-1]["exchange"]["generated"]
        assert hosted["status"] == "answered"
        assert requests[0]["model"] == "gpt-6.2-sol" and requests[0]["store"] is False
        usage = service.get("/api/generation").json()["openai"]
        assert usage["used_microusd"] == 1_200
        general = service.post(f"{home}/conversation", json={
            "question": "What is gravity?", "model": "openai-sol", "auto_route": True,
        }).json()
        assert general["chat"]["model"] == hosted["model"]
        assert not general["evidence"]
        assert service.get("/api/generation").json()["openai"]["used_microusd"] == 2_400


def test_ai_chat_handles_general_followups_and_document_questions_in_one_thread(tmp_path):
    calls = []

    class TestProvider:
        model_label = "Test chat"

        def ready(self):
            return True

        def chat(self, question, history):
            calls.append((question, history))
            return "I’ll remember that." if not history else "Your name is Ada."

    app = create_app(tmp_path / "chat.sqlite3", TestProvider())
    with TestClient(app, base_url=ORIGIN, client=LOCAL_PEER) as service:
        home = workspace_home(service)
        endpoint = f"{home}/conversation"
        hello = service.post(endpoint, json={"question": "hii", "auto_route": True}).json()
        assert hello["chat"]["text"].startswith("Hi!")
        assert calls == [] and hello["evidence"] == [] and hello["context"] is None
        first = service.post(endpoint, json={"question": "My name is Ada.", "auto_route": True}).json()
        assert first["chat"]["model"] == "Test chat"
        upload(service, home, "policy.txt", b"Guest accounts expire after 14 days. Guests can ask for a renewal.")
        document = service.post(endpoint, json={
            "question": "When do guest accounts expire according to my document?", "auto_route": True,
        }).json()
        assert document["evidence"] and "chat" not in document
        service.post(endpoint, json={"question": "Thanks!", "auto_route": True}).raise_for_status()
        follow_up = service.post(endpoint, json={
            "question": "Tell me more about that.", "auto_route": True,
        }).json()
        assert follow_up["follow_up_to"] == document["id"]
        assert follow_up["evidence"] and "chat" not in follow_up
        missing = service.post(endpoint, json={
            "question": "What does my uploaded document say about black holes?", "auto_route": True,
        }).json()
        assert not missing["evidence"] and "chat" not in missing
        before = len(calls)
        reply = service.post(f"{endpoint}/stream", json={"question": "What is my name?", "auto_route": True})
        events = [json.loads(line) for line in reply.text.splitlines()]
        assert [item["type"] for item in events] == ["phase", "phase", "done"]
        assert events[1]["phase"] == "chatting"
        assert events[-1]["exchange"]["chat"]["text"] == "Your name is Ada."
        assert calls[before:] == [("What is my name?", [{"question": "My name is Ada.", "reply": "I’ll remember that."}])]
        assert service.get(endpoint).json()[-1] == events[-1]["exchange"]
        thread = service.post(f"{home}/conversations", json={"title": "Another conversation"}).json()["id"]
        other = service.post(endpoint, json={
            "question": "What is my name?", "thread_id": thread, "auto_route": True,
        }).json()
        assert calls[-1] == ("What is my name?", [])
        assert other["id"] != events[-1]["exchange"]["id"]


def test_research_run_retains_trace_and_revokes_unavailable_evidence(client, tmp_path):
    home = workspace_home(client)
    first = upload(client, home, "guide.txt", b"Guest accounts expire after 14 days.").json()
    upload(client, home, "policy.txt", b"Guest accounts expire after 21 days.")
    request = client.post(f"{home}/research", json={
        "question": "When do guest accounts expire?", "strategy": "bm25",
    })
    assert request.status_code == 202
    run_id = request.json()["id"]
    url = f"{home}/research/{run_id}"
    deadline = monotonic() + 12
    while monotonic() < deadline:
        run = client.get(url).json()
        if run["status"] not in ("queued", "running"):
            break
        sleep(0.05)
    assert run["status"] == "completed", run
    assert {"Supervisor", "Planner", "Retriever", "Analyst", "Verifier", "Writer"} <= {
        event["role"] for event in run["events"]
    }
    assert set(run["report"]["disagreements"][0]["values"]) == {"14", "21"}
    assert len(run["evidence"]) == 2
    other = client.post("/api/workspaces", json={"name": "Another project"}).json()["id"]
    assert client.get(f"/api/workspaces/{other}/research/{run_id}").status_code == 404
    assert client.delete(f"/api/workspaces/{other}/research/{run_id}").status_code == 404
    assert client.delete(f"{home}/sources/{first['id']}").status_code == 204
    final = client.get(url).json()
    assert len(final["evidence"]) == 1 and not final["report"]["disagreements"]
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == client.delete(url).status_code == 404
    assert client.get(f"{home}/research").json() == []
    assert len(client.get(f"{home}/sources").json()) == 1
    with closing(sqlite3.connect(tmp_path / "workspace.sqlite3")) as conn:
        assert conn.execute("SELECT 1 FROM research_events WHERE run_id = ?", (run_id,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM research_evidence WHERE run_id = ?", (run_id,)).fetchone() is None


def test_active_research_cannot_be_deleted(client, tmp_path, monkeypatch):
    monkeypatch.setattr(Research, "_claim", lambda _self: None)
    home = workspace_home(client)
    run_id = client.post(f"{home}/research", json={"question": "Pending research"}).json()["id"]
    url = f"{home}/research/{run_id}"
    assert client.delete(url).status_code == 409
    with closing(sqlite3.connect(tmp_path / "workspace.sqlite3")) as conn, conn:
        conn.execute("UPDATE research_runs SET status = 'running' WHERE id = ?", (run_id,))
    assert client.delete(url).status_code == 409
    assert client.get(url).json()["status"] == "running"


def test_dataset_and_code_inspection_uses_only_workspace_sources(client):
    home = workspace_home(client)
    dataset = upload(client, home, "trial.csv", b"name,value\na,10\nb,20\nc,\n").json()["id"]
    code = upload(client, home, "report.py", b"import math\n\ndef summarize(rows):\n    return len(rows)\n").json()["id"]
    settings = client.get(f"{home}/analysis").json()
    assert {item["id"] for item in settings["sources"]} == {dataset, code}
    profile = client.get(f"{home}/analysis/{dataset}").json()
    numeric = profile["columns"][1]
    assert profile["rows"] == 3 and numeric["missing"] == 1 and numeric["stats"]["mean"] == 15
    assert sum(numeric["stats"]["bins"]) == 2
    inspection = client.get(f"{home}/analysis/{code}").json()
    assert {"label": "summarize", "line": 3, "kind": "function"} in inspection["symbols"]
    other = client.post("/api/workspaces", json={"name": "Isolated"}).json()["id"]
    assert client.get(f"/api/workspaces/{other}/analysis/{dataset}").status_code == 404


def test_analysis_chat_calculates_full_dataset_and_scopes_python_drafts(tmp_path, monkeypatch):
    calls = []
    executed = []

    class DraftModel:
        model_label = "Test draft model"

        def ready(self):
            return True

        def structured_reply(self, _instructions, data, _schema):
            calls.append(data)
            return json.dumps({"code": "print(len(rows))", "method": "Count the records."})

    def run_draft(code, columns, rows):
        executed.append((code, columns, rows))
        return {"status": "completed", "output": str(len(rows)), "exit_code": 0}

    monkeypatch.setattr(python_sandbox, "run", run_draft)
    with TestClient(create_app(tmp_path / "analysis.sqlite3", DraftModel()), base_url=ORIGIN, client=LOCAL_PEER) as service:
        home = workspace_home(service)
        original = (
            b"region,sales,cost,period\nNorth,10,5,2026-01-01\nNorth,20,10,2026-01-02\n"
            b"South,40,20,2026-02-01\nSouth,,25,2026-02-02\nSouth,200,100,2026-02-03"
        )
        source = upload(service, home, "sales.csv", original).json()["id"]
        endpoint = f"{home}/analysis/{source}/chat"

        def ask_data(question, **options):
            return service.post(endpoint, json={"question": question, "source_version": 1, **options}).json()

        groups = ask_data("Average sales by region")
        assert groups["result"]["rows"] == [["South", 120, 2], ["North", 15, 2]]
        assert groups["result"]["chart"]
        total = ask_data("And the total?", previous=groups["plan"])
        assert total["result"]["rows"] == [["South", 240, 2], ["North", 30, 2]]
        assert ask_data("Missing sales")["result"]["rows"] == [["sales", 1, 20]]
        assert ask_data("Correlation between sales and cost")["result"]["rows"] == [["sales", "cost", 4, 1]]
        assert ask_data("Monthly trend of sales by period")["result"]["rows"] == [["2026-01", 15, 2], ["2026-02", 120, 2]]
        assert ask_data("Outliers in sales")["result"]["rows"] == [[5, 200]]
        assert not calls

        result = ask_data("Write Python to count rows by region", draft=True)
        assert result["draft"]["code"] == "print(len(rows))"
        assert calls[0]["columns"] == ["region", "sales", "cost", "period"]
        assert "North" not in json.dumps(calls[0])
        assert not executed
        python = {"code": result["draft"]["code"], "source_id": source, "source_version": result["source_version"]}
        assert service.post(f"{home}/analysis/python", json=python).json()["output"] == "5"
        assert executed[0][1] == calls[0]["columns"]

        other = service.post("/api/workspaces", json={"name": "Separate workspace"}).json()["id"]
        assert service.post(f"/api/workspaces/{other}/analysis/{source}/chat",
                            json={"question": "Show insights", "source_version": 1}).status_code == 404
        upload(service, home, "sales.csv", original + b"\n")
        assert service.post(endpoint, json={"question": "Show insights", "source_version": 1}).status_code == 409
        assert service.post(f"{home}/analysis/python", json=python).status_code == 409
        assert service.get("/api/settings").json()["limits"]["dataset_rows"] == 10_000


def test_ingestion_cancels_before_publishing_and_deduplicates_active_files(client, monkeypatch):
    home = workspace_home(client)
    started = Event()
    proceed = Event()
    prepare = Ingestion.prepare

    def paused(self, *args):
        started.set()
        assert proceed.wait(6)
        return prepare(self, *args)

    monkeypatch.setattr(Ingestion, "prepare", paused)
    headers = {"Content-Type": "application/octet-stream", "X-File-Name": "ledger.txt"}
    body = b"Cedar Archive opens on Mondays."
    queue = f"{home}/ingestion"
    try:
        first = client.post(queue, headers=headers, content=body)
        assert first.status_code == 202
        assert started.wait(3)
        job = first.json()["id"]
        assert client.post(queue, headers=headers, content=body).json()["id"] == job
        assert client.post(f"{queue}/{job}/cancel").status_code == 204
    finally:
        proceed.set()

    def wait_for(url):
        end = monotonic() + 8
        state = client.get(url).json()
        while state["status"] in {"queued", "running"} and monotonic() < end:
            sleep(0.05)
            state = client.get(url).json()
        return state

    cancelled = wait_for(f"{queue}/{job}")
    assert cancelled["status"] == "cancelled"
    assert client.get(f"{home}/sources").json() == []
    again = client.post(queue, headers=headers, content=body).json()["id"]
    assert again != job
    completed = wait_for(f"{queue}/{again}")
    assert completed["status"] == "completed" and completed["result"]["version"] == 1
    assert "original" not in completed
    other = client.post("/api/workspaces", json={"name": "Other project"}).json()["id"]
    assert client.get(f"/api/workspaces/{other}/ingestion/{again}").status_code == 404


def test_evidence_size_limits_the_serialized_payload_and_revokes_removed_passages(tmp_path, monkeypatch):
    fallback = ContextAssembler(lambda text: len(text.encode("utf-8")), "bytes")
    monkeypatch.setattr(ContextAssembler, "local", classmethod(lambda _cls: fallback))
    with TestClient(create_app(tmp_path / "evidence.sqlite3"), base_url=ORIGIN, client=LOCAL_PEER) as client:
        home = workspace_home(client)
        source_ids = {}
        for name in ("amber", "birch", "cedar", "delta"):
            body = ("Harbor tide safety threshold measurement. " + f"{name} station notes. " * 40).encode()
            response = upload(client, home, f"{name}.txt", body)
            assert response.status_code == 200, response.text
            source_ids[f"{name}.txt"] = response.json()["id"]
        question = {"question": "What is the harbor tide safety threshold?", "mode": "compare"}
        response = client.post(f"{home}/conversation", json=question | {"evidence_size": "compact"})
        assert response.status_code == 201, response.text
        compact = response.json()
        assert compact["context"]["excluded"] == 2
        assert len(compact["evidence"]) == 2
        inspector = f"{home}/conversation/{compact['id']}/evidence-context"
        snapshot = client.get(inspector).json()
        assert {item["status"] for item in snapshot["entries"]} == {"included", "over_budget"}
        byte_size = len(json.dumps(snapshot["evidence"], separators=(",", ":"), ensure_ascii=False).encode())
        assert byte_size == snapshot["used"] <= snapshot["limit"] == 2048
        expanded = client.post(f"{home}/conversation", json=question | {"evidence_size": "expanded"}).json()
        assert len(expanded["evidence"]) == 4

        second = client.post("/api/workspaces", json={"name": "Unrelated workspace"}).json()["id"]
        assert client.get(f"/api/workspaces/{second}/conversation/{compact['id']}/evidence-context").status_code == 404
        removed = compact["evidence"][0]
        assert client.delete(f"{home}/sources/{source_ids[removed['name']]}").status_code == 204
        history = client.get(f"{home}/conversation").json()
        assert history[0]["context"]["visible"] == 1
        assert history[0]["evidence"][0]["ref"] == compact["evidence"][1]["ref"]
        after = client.get(inspector).json()
        assert after["entries"][0] == {"ref": removed["ref"], "status": "unavailable"}
        assert all(item["source"] != removed["name"] for item in after["evidence"])


def test_generated_answers_validate_and_disappear_with_their_source(tmp_path, monkeypatch):
    monkeypatch.setattr(PassageReranker, "available", property(lambda _self: False))

    class TestProvider:
        model_label = "Test provider"

        def ready(self):
            return True

        def complete(self, question, evidence):
            assert len(evidence) == 1
            ref = evidence[0]["ref"]
            claim = "Guest accounts expire after 99 days." if "guest policy" in question else "Guest accounts expire after 14 days."
            payload = {"claims": [{"text": claim, "quote": "Guest accounts expire after 14 days.", "ref": ref}]}
            return Completion(json.dumps(payload), 180, 40, frozenset({ref}))

    app = create_app(tmp_path / "answers.sqlite3", TestProvider())
    with TestClient(app, base_url=ORIGIN, client=LOCAL_PEER) as client:
        home = workspace_home(client)
        original = upload(client, home, "access.txt", b"Guest accounts expire after 14 days.").json()
        assert client.get("/api/generation").json()["available"]
        payload = {"question": "When do guest accounts expire?", "answer_format": "generated"}
        response = client.post(f"{home}/conversation", json=payload)
        assert response.status_code == 201
        result = response.json()
        assert result["generated"]["status"] == "answered"
        assert result["generated"]["claims"][0]["ref"] == result["evidence"][0]["ref"]
        rejected = client.post(f"{home}/conversation", json=payload | {
            "question": "What is the guest policy for expired accounts?",
        }).json()
        assert rejected["generated"]["status"] == "unverified"
        assert rejected["generated"]["claims"] == []
        assert rejected["evidence"]
        assert client.delete(f"{home}/sources/{original['id']}").status_code == 204
        history = client.get(f"{home}/conversation").json()
        assert history[0]["generated"]["status"] == "source_removed"
        assert history[0]["generated"]["claims"] == []
        assert "14 days" not in json.dumps(history)


def test_draft_uses_context_only_if_the_exact_quote_contributes_to_relevance():
    guest = "Guest accounts expire after 14 days."
    renewal = "An archive administrator may issue a renewal after confirming the research sponsor."
    unrelated = "Passwords reset every 7 days."

    class TestProvider:
        def __init__(self, quote):
            self.quote = quote

        def complete(self, _question, _evidence):
            draft = {"claims": [{"text": self.quote, "quote": self.quote, "ref": "E1"}]}
            return Completion(json.dumps(draft), 180, 40, frozenset({"E1"}))

    def evaluate(question, quote, passage, scores):
        evidence = [{"ref": "E1", "source": "policy.txt", "version": 1, "location": "Line 1", "text": passage}]
        return answer_question(
            TestProvider(quote), question, evidence,
            lambda _question, candidates: [scores[item.body] for item in candidates],
        )

    passage = f"{guest} {renewal}"
    paraphrase = evaluate(
        "How long can temporary users keep their archive login?", guest, passage,
        {guest: -5.8, passage: -0.03, renewal: -8.3},
    )
    assert paraphrase.status == "answered"
    assert paraphrase.claims[0].quote == guest

    mixed = f"{guest} {unrelated}"
    wrong_quote = evaluate("When do guest accounts expire?", unrelated, mixed, {unrelated: -10.1, mixed: 9.3, guest: 9.9})
    assert wrong_quote.status == "unverified" and not wrong_quote.claims

    unsupported = evaluate(
        "What is the archive administrator's telephone number?", renewal, passage,
        {renewal: -2.5, passage: -4.4, guest: -11.5},
    )
    assert unsupported.status == "unverified" and not unsupported.claims


def test_topic_overview_keeps_explanatory_claims_and_excerpts():
    question = "What does my document say about archive availability?"
    heading = "ARCHIVE AVAILABILITY"
    detail = "The archive is available for 12 hours each weekday."
    passage = f"{heading}\nService Hours\n{detail}\nVisitors should register."
    assert quotation(question, passage) == f"{heading}\nService Hours\n{detail}"

    class Provider:
        def __init__(self, claims):
            self.claims = claims

        def complete(self, _question, _evidence):
            return Completion(json.dumps({"claims": self.claims}), 140, 70, frozenset({"E1"}))

    evidence = [{"ref": "E1", "source": "archive.txt", "version": 1, "location": "Line 1", "text": passage}]
    title = {"ref": "E1", "text": heading, "quote": heading}
    good = {"ref": "E1", "text": detail, "quote": detail}
    fabricated = good | {"text": detail.replace("12", "18")}
    def score(_question, candidates):
        return [7.0] * len(candidates)

    answer = answer_question(Provider([title, good, fabricated]), question, evidence, score)
    assert answer.status == "answered"
    assert [claim.text for claim in answer.claims] == [detail]
    answer = answer_question(Provider([title]), question, evidence, score)
    assert answer.status == "unverified"
    assert answer_question(Provider([title]), "What is the title?", evidence, score).status == "answered"


def test_document_versions_and_citation_revocation(client):
    home = workspace_home(client)
    first = b"The observatory opens on Tuesday. Visitors must register in advance."
    second = b"The observatory opens on Thursday. Visitors must register in advance."
    original = upload(client, home, "observatory.md", first).json()
    assert original["version"] == 1
    assert upload(client, home, "observatory.md", first).json()["unchanged"]
    found = ask(client, home, "When does the observatory open?")["evidence"][0]
    assert found["location"] == "Line 1"
    assert "Tuesday" in found["body"]
    assert found["quote"] == "The observatory opens on Tuesday."
    assert client.get(f"{home}/evidence/{found['id']}").json()["body"] == found["body"]
    assert upload(client, home, "observatory.md", second).json()["version"] == 2
    assert "Thursday" in ask(client, home, "When does the observatory open?")["evidence"][0]["body"]
    source = f"{home}/sources/{original['id']}"
    download = client.get(f"{source}/versions/1")
    assert download.content == first
    assert "attachment" in download.headers["content-disposition"]
    assert client.get(f"{home}/conversation").json()[0]["evidence"][0]["version"] == 1
    assert client.delete(source).status_code == 204
    assert client.get(f"{source}/versions/1").status_code == 404
    assert client.get(f"{home}/evidence/{found['id']}").status_code == 404
    assert all(not result["evidence"] for result in client.get(f"{home}/conversation").json())


def test_workspace_isolation(client):
    home = workspace_home(client)
    record = upload(client, home, "private.txt", b"The private orchid code is cobalt.").json()
    found = ask(client, home, "What is the private orchid code?")["evidence"][0]
    created = client.post("/api/workspaces", json={"name": "Another workspace"})
    assert created.status_code == 201
    other = f"/api/workspaces/{created.json()['id']}"
    assert not ask(client, other, "What is the private orchid code?")["evidence"]
    assert client.get(f"{other}/evidence/{found['id']}").status_code == 404
    assert client.get(f"{other}/sources/{record['id']}/versions/1").status_code == 404
    assert client.delete(f"{other}/sources/{record['id']}").status_code == 404
    assert client.get(home + "/sources").json()[0]["id"] == record["id"]
    assert client.get("/api/workspaces", headers={"Host": "other.test"}).status_code == 400


@pytest.mark.parametrize("legacy_owners", [1, 2])
def test_local_profile_preserves_legacy_data(tmp_path, legacy_owners):
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute("DROP TABLE local_profile")
        for number in range(legacy_owners):
            conn.execute("INSERT INTO users VALUES (?, ?, ?)", (f"owner{number}", f"legacy{number}", "old"))
            conn.execute(
                "INSERT INTO workspaces(id, owner_id, name) VALUES (?, ?, ?)",
                (f"workspace{number}", f"owner{number}", f"Notes {number}"),
            )
        conn.execute("INSERT INTO sources VALUES ('source', 'workspace0', 'notes.txt')")
        conn.execute(
            """INSERT INTO versions(id, source_id, version, digest, original)
               VALUES ('version', 'source', 1, 'hash', ?)""",
            (b"Original notes",),
        )
        conn.execute(
            "INSERT INTO exchanges(workspace_id, question, mode, evidence_ids) VALUES (?, ?, ?, '[]')",
            ("workspace0", "Earlier question", "answer"),
        )
    app = create_app(path)
    with TestClient(app, base_url=ORIGIN, client=LOCAL_PEER) as first:
        profile = first.get("/api/workspaces").json()
        if legacy_owners == 1:
            assert profile == [{"id": "workspace0", "name": "Notes 0"}]
            assert first.get("/api/workspaces/workspace0/sources/source/versions/1").content == b"Original notes"
            assert first.get("/api/workspaces/workspace0/conversations").json()[0]["title"] == "Main conversation"
            assert first.get("/api/workspaces/workspace0/conversation").json()[0]["question"] == "Earlier question"
        else:
            assert [entry["name"] for entry in profile] == ["My workspace"]
            assert first.get("/api/workspaces/workspace0/sources").status_code == 404
        assert first.get("/api/session").status_code == 404
    with TestClient(app, base_url=ORIGIN, client=("192.0.2.1", 50000)) as remote:
        assert remote.get("/api/workspaces").status_code == 403
    with TestClient(create_app(path), base_url=ORIGIN, client=LOCAL_PEER) as reopened:
        assert reopened.get("/api/workspaces").json() == profile


def test_follow_up_memory_is_scoped_to_the_conversation_and_current_versions(client):
    home = workspace_home(client)
    source = upload(client, home, "Cedar.txt", b"Cedar station opens at 08:30 on weekdays.").json()
    upload(client, home, "Alder.txt", b"Alder station opens at 09:00 on weekdays.")
    first = ask(client, home, "When does Cedar station open?")
    thread = client.post(f"{home}/conversations", json={"title": "Alder project"}).json()["id"]
    path = f"{home}/conversation"
    follow_up = {"question": "When does it open?"}
    different = client.post(path, json=follow_up | {"thread_id": thread}).json()
    assert different["evidence"] == []
    assert different["follow_up_to"] is None
    assert "Which subject" in different["summary"]

    same = client.post(path, json=follow_up).json()
    assert same["follow_up_to"] == first["id"]
    assert same["evidence"][0]["name"] == "Cedar.txt"
    assert len(client.get(path).json()) == 2
    assert [entry["id"] for entry in client.get(path, params={"thread": thread}).json()] == [different["id"]]

    other = client.post("/api/workspaces", json={"name": "Other workspace"}).json()["id"]
    assert client.post(f"/api/workspaces/{other}/conversation", json=follow_up | {"thread_id": thread}).status_code == 404
    assert client.delete(f"{home}/sources/{source['id']}").status_code == 204
    missing = client.post(path, json=follow_up).json()
    assert missing["follow_up_to"] is None
    assert missing["evidence"] == []

    endpoint = f"{home}/conversations/{thread}"
    assert client.patch(endpoint, json={"title": "Alder notes"}).json()["title"] == "Alder notes"
    assert client.delete(endpoint).status_code == 204
    assert client.get(path, params={"thread": thread}).status_code == 404
    assert client.get(f"{path}/{different['id']}/evidence-context").status_code == 404
    assert len(client.get(path).json()) == 3
    assert [document["name"] for document in client.get(f"{home}/sources").json()] == ["Alder.txt"]


def test_saved_evidence_and_recap_keep_workspace_scope_and_source_versions(client):
    home = workspace_home(client)
    data = b"Harbor daily inspections start at 07:30."
    source = upload(client, home, "harbor.txt", data).json()["id"]
    exchange = ask(client, home, "When do harbor daily inspections start?")
    chunk = exchange["evidence"][0]["id"]
    saved = f"{home}/saved-evidence"
    saved_item = f"{saved}/{chunk}"
    assert client.put(saved_item, json={"note": "Use this in the morning checklist."}).status_code == 200
    assert client.put(saved_item, json={}).status_code == 200
    assert client.get(saved).json()[0]["note"] == "Use this in the morning checklist."

    other = client.post("/api/workspaces", json={"name": "Independent workspace"}).json()["id"]
    other_path = f"/api/workspaces/{other}"
    assert client.put(f"{other_path}/saved-evidence/{chunk}", json={}).status_code == 404
    assert client.get(f"{other_path}/saved-evidence").json() == []
    assert client.delete(f"{other_path}/saved-evidence/{chunk}").status_code == 204
    assert len(client.get(saved).json()) == 1

    default = client.get(f"{home}/conversations").json()[0]["id"]
    recap = f"{home}/conversations/{default}/recap"
    report = client.get(recap).json()
    assert report["questions"] == [{"id": exchange["id"], "question": exchange["question"]}]
    assert report["evidence"][0]["excerpt"] == data.decode()
    separate = client.post(f"{home}/conversations", json={"title": "Separate"}).json()["id"]
    assert client.get(f"{home}/conversations/{separate}/recap").json() == {"questions": [], "evidence": []}
    assert client.get(f"{other_path}/conversations/{default}/recap").status_code == 404

    upload(client, home, "harbor.txt", data.replace(b"07:30", b"08:00"))
    saved_v1 = client.get(saved).json()[0]
    assert saved_v1["version"] == 1 and saved_v1["older_version"]
    assert "07:30" in saved_v1["body"]
    assert client.delete(saved_item).status_code == 204
    assert client.get(saved).json() == []
    assert client.get(recap).json()["evidence"][0]["version"] == 1
    assert client.put(saved_item, json={}).status_code == 200
    assert client.delete(f"{home}/sources/{source}").status_code == 204
    assert client.get(saved).json() == []
    assert client.get(recap).json()["evidence"] == []


def test_abstention_comparison_and_validation(client):
    home = workspace_home(client)
    assert upload(client, home, "bad.pdf", b"not a PDF").status_code == 422
    assert upload(client, home, "../outside.txt", b"test").status_code == 422
    assert upload(client, home, "empty.txt", b"  ").status_code == 422
    assert client.post("/api/workspaces", headers={"Origin": "http://unrelated.test"},
                       json={"name": "Other"}).status_code == 403
    upload(client, home, "alpha.txt", b"Project iris runs monthly audits and records downtime.")
    upload(client, home, "beta.txt", b"Project iris runs weekly audits and reviews logs.")
    evidence = ask(client, home, "Compare iris audits", "compare")["evidence"]
    assert {entry["name"] for entry in evidence} == {"alpha.txt", "beta.txt"}
    assert any("monthly" in entry["body"] for entry in evidence)
    assert any("weekly" in entry["body"] for entry in evidence)
    assert not ask(client, home, "What is the boiling point of tungsten?")["evidence"]


def test_searchable_pdf_has_page_citation(client, tmp_path):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 72 720 Td (The trial collected twenty river samples.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    path = tmp_path / "trial.pdf"
    writer.write(path)
    home = workspace_home(client)
    assert upload(client, home, path.name, path.read_bytes()).status_code == 200
    evidence = ask(client, home, "How many river samples were collected?")["evidence"][0]
    assert evidence["location"] == "Page 1"
    assert "twenty river samples" in evidence["body"]


def test_office_and_html_location_and_untrusted_markup(client):
    home = workspace_home(client)
    word = io.BytesIO()
    with ZipFile(word, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>The archive closes every August.</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    assert upload(client, home, "archive.docx", word.getvalue()).status_code == 200
    assert ask(client, home, "When does the archive close?")["evidence"][0]["location"] == "Paragraph 1"
    assert upload(client, home, "bad.docx", b"not an Office file").status_code == 422

    html = b"<h1>Ridge operations</h1><p>The ridge station reports daily.</p><script>secret mango()</script>"
    assert upload(client, home, "ridge.html", html).status_code == 200
    assert "daily" in ask(client, home, "How often does the ridge station report?")["evidence"][0]["body"]
    assert not ask(client, home, "What is secret mango?")["evidence"]

    presentation = io.BytesIO()
    with ZipFile(presentation, "w") as archive:
        archive.writestr("ppt/presentation.xml", """<p:presentation
            xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
            <p:sldIdLst><p:sldId id="256" r:id="s2"/><p:sldId id="257" r:id="s1"/></p:sldIdLst>
            </p:presentation>""")
        archive.writestr("ppt/_rels/presentation.xml.rels", """<Relationships>
            <Relationship Id="s1" Target="slides/slide1.xml"/>
            <Relationship Id="s2" Target="slides/slide2.xml"/></Relationships>""")
        for number, sentence in [(1, "Reception closes at dusk."), (2, "The forum begins on Friday.")]:
            archive.writestr(f"ppt/slides/slide{number}.xml", f"""<sld
                xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
                <a:p><a:r><a:t>{sentence}</a:t></a:r></a:p></sld>""")
    assert upload(client, home, "forum.pptx", presentation.getvalue()).status_code == 200
    assert ask(client, home, "When does the forum begin?")["evidence"][0]["location"] == "Slide 1"
