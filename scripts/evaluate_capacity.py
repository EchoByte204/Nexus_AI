"""Measure local ingestion and retrieval against a disposable Nexus workspace."""

import argparse
import json
import os
import platform
import sys
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from fastapi.testclient import TestClient

from nexus.documents import MAX_TEXT, MAX_UPLOAD
from nexus.knowledge import MAX_WORKSPACE_BYTES
from nexus.web import create_app

CHECKPOINTS = (10, 50, 100)
BATCH_SIZE = 10
PASSAGES_PER_FILE = 30
SEARCH_COUNT = 30
FILLER = (
    "This fictional station log describes routine equipment checks, storage conditions, and shift notes. "
    "The records summarize sensor readings, maintenance dates, and sampling procedures for the archive. "
)


def corpus_file(number: int) -> bytes:
    lines = [
        f"Field station {number} logged beacon{number:03}{passage:03} in the experiment journal. " + FILLER * 3
        for passage in range(1, PASSAGES_PER_FILE + 1)
    ]
    return ("\n".join(lines) + "\n").encode()


def upload(client: TestClient, endpoint: str, filename: str, content: bytes, *, queued: bool = False):
    return client.request(
        "POST" if queued else "PUT", endpoint + ("/ingestion" if queued else "/sources"),
        headers={"Content-Type": "application/octet-stream", "X-File-Name": filename},
        content=content,
    )


def ingest_batch(client: TestClient, endpoint: str, numbers: range) -> tuple[float, int]:
    started = perf_counter()
    jobs = set()
    total = 0
    for number in numbers:
        original = corpus_file(number)
        total += len(original)
        result = upload(client, endpoint, f"station-{number:03}.txt", original, queued=True)
        result.raise_for_status()
        jobs.add(result.json()["id"])
    while perf_counter() - started < 60:
        reply = client.get(endpoint + "/ingestion")
        reply.raise_for_status()
        for job in reply.json():
            if job["id"] not in jobs or job["status"] in {"queued", "running"}:
                continue
            if job["status"] != "completed":
                raise RuntimeError(f"{job['name']} failed: {job['error'] or job['status']}")
            jobs.remove(job["id"])
        if not jobs:
            return perf_counter() - started, total
        sleep(0.02)
    raise TimeoutError("The upload batch did not finish within 60 seconds.")


def search(client: TestClient, endpoint: str, strategy: str, question: str) -> tuple[float, list[dict]]:
    started = perf_counter()
    reply = client.post(endpoint + "/conversation", json={"question": question, "strategy": strategy})
    elapsed = (perf_counter() - started) * 1000
    reply.raise_for_status()
    return elapsed, reply.json()["evidence"]


def search_sample(client: TestClient, endpoint: str, strategy: str, sources: dict[str, dict]) -> dict:
    times = []
    found = 0
    for index in range(SEARCH_COUNT):
        number = (index * 37) % len(sources) + 1
        passage = index % PASSAGES_PER_FILE + 1
        tag = f"beacon{number:03}{passage:03}"
        elapsed, evidence = search(client, endpoint, strategy, f"Which field station logged {tag}?")
        times.append(elapsed)
        source = sources[f"station-{number:03}.txt"]["id"]
        found += any(item["source_id"] == source and tag in item["body"] for item in evidence)
    return {
        "queries": len(times), "target_passage_hits": found, "median_ms": round(median(times), 2),
        "p95_ms": round(sorted(times)[ceil(0.95 * len(times)) - 1], 2),
    }


def expect_rejection(response, status: int, message: str) -> None:
    if response.status_code != status or message not in response.json().get("detail", ""):
        raise RuntimeError(f"Expected {status} and {message!r}, got {response.status_code}: {response.text}")


def verify_limits(client: TestClient, endpoint: str) -> dict:
    expect_rejection(upload(client, endpoint, "overflow.txt", b"Extra passage for the capacity check."),
                     409, "too many searchable passages")
    upload(client, endpoint, "station-001.txt", b"Shorter replacement version.").raise_for_status()
    expect_rejection(upload(client, endpoint, "overflow.txt", b"Extra source for the capacity check."),
                     409, "source limit")
    workspace = client.post("/api/workspaces", json={"name": "Storage boundary check"})
    workspace.raise_for_status()
    storage = "/api/workspaces/" + workspace.json()["id"]
    expect_rejection(upload(client, storage, "large.html", b"x" * (MAX_UPLOAD + 1)), 413, "12 MiB")
    expect_rejection(upload(client, storage, "large.txt", b"x" * (MAX_TEXT + 1)), 422, "too much text")
    whole, rest = divmod(MAX_WORKSPACE_BYTES, MAX_UPLOAD)
    for number, length in enumerate([MAX_UPLOAD] * whole + ([rest] if rest else []), start=1):
        prefix = f"<p>Fictional HTML version {number}.</p><!--".encode()
        data = prefix + b"x" * (length - len(prefix) - 3) + b"-->"
        response = upload(client, storage, "versions.html", data)
        response.raise_for_status()
        if response.json()["version"] != number:
            raise RuntimeError("The storage probe did not create the expected version.")
    expect_rejection(upload(client, storage, "versions.html", b"<p>One more version.</p>"), 409, "workspace is full")
    return {
        "passage_limit_rejected": True, "source_limit_rejected": True,
        "largest_accepted_upload_bytes": MAX_UPLOAD, "oversize_upload_rejected": True,
        "oversize_extracted_text_rejected": True, "original_version_bytes_accepted": MAX_WORKSPACE_BYTES,
        "additional_version_rejected": True,
    }


def evaluate(client: TestClient, *, hybrid: bool, quality: bool) -> dict:
    endpoint = "/api/workspaces/" + client.get("/api/workspaces").json()[0]["id"]
    available = client.get("/api/retrieval").json()
    if hybrid and "hybrid" not in available:
        raise RuntimeError("Install the local embedding model to run the hybrid capacity test.")
    elapsed = 0.0
    total_bytes = 0
    checkpoints = []
    for start in range(1, CHECKPOINTS[-1] + 1, BATCH_SIZE):
        count = start + BATCH_SIZE - 1
        seconds, size = ingest_batch(client, endpoint, range(start, count + 1))
        elapsed += seconds
        total_bytes += size
        if count not in CHECKPOINTS:
            continue
        sources = {row["name"]: row for row in client.get(endpoint + "/sources").json()}
        passages = sum(source["passages"] for source in sources.values())
        if len(sources) != count or passages != count * PASSAGES_PER_FILE:
            raise RuntimeError("The indexed corpus does not match the benchmark fixture.")
        checkpoints.append({
            "files": count, "passages": passages, "original_bytes": total_bytes,
            "ingestion_seconds": round(elapsed, 2), "keyword": search_sample(client, endpoint, "bm25", sources),
        })
        print(f"Measured ingestion and keyword search at {count} files.", file=sys.stderr)
    if hybrid:
        print("Measuring first-run and cached hybrid search at 100 files.", file=sys.stderr)
        cold, _ = search(client, endpoint, "hybrid", "Which field station logged beacon001001?")
        checkpoints[-1]["hybrid_first_search_ms"] = round(cold, 2)
        checkpoints[-1]["hybrid_cached"] = search_sample(client, endpoint, "hybrid", sources)
    report = {
        "python": platform.python_version(), "system": platform.system(), "machine": platform.machine(),
        "checkpoints": checkpoints, "boundaries": verify_limits(client, endpoint),
    }
    if quality:
        print("Running the Evaluation Lab fixtures.", file=sys.stderr)
        response = client.post("/api/evaluation/comparison?dataset=validation")
        response.raise_for_status()
        report["retrieval_validation"] = {
            run["retriever"]["label"]: run["metrics"] for run in response.json()["runs"]
        }
        if client.get("/api/generation").json()["local_available"]:
            answer = client.post("/api/evaluation/answers?model=local")
            answer.raise_for_status()
            result = answer.json()
            report["local_answers"] = {
                "model": result["model"], **result["metrics"],
                "cases": {case["id"]: case["passed"] for case in result["cases"]},
            }
        else:
            report["local_answers"] = {"status": "model_unavailable"}
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hybrid", action="store_true", help="Measure first and cached hybrid searches.")
    parser.add_argument("--quality", action="store_true", help="Also run the local Evaluation Lab fixtures.")
    args = parser.parse_args()
    os.environ["OPENAI_API_KEY"] = ""
    os.environ["HF_HUB_OFFLINE"] = "1"
    with TemporaryDirectory(prefix="nexus-capacity-") as scratch, TestClient(
        create_app(Path(scratch) / "capacity.sqlite3"), base_url="http://localhost", client=("127.0.0.1", 50000),
    ) as client:
        report = evaluate(client, hybrid=args.hybrid, quality=args.quality)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
