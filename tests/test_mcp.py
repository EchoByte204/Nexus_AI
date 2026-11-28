import asyncio
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nexus.mcp_gateway import GatewayConfig, GatewayError, MCPGateway
from nexus.semantic import SemanticSearch
from nexus.web import create_app


def gateway(arguments, tools, monkeypatch):
    paths = [str(Path.cwd())]
    if os.environ.get("PYTHONPATH"):
        paths.append(os.environ["PYTHONPATH"])
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(paths))
    return MCPGateway(GatewayConfig.model_validate({"connectors": {"fixture": {
        "command": sys.executable, "cwd": Path.cwd(), "args": arguments,
        "allow_tools": tools, "env_names": ["PYTHONPATH"],
    }}}))


def test_workspace_mcp_retrieval_and_gateway_allowlist(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    database = tmp_path / "workspace.sqlite3"
    with TestClient(create_app(database), base_url="http://localhost", client=("127.0.0.1", 50000)) as app:
        workspace = app.get("/api/workspaces").json()[0]["id"]
        other = app.post("/api/workspaces", json={"name": "Another project"}).json()["id"]
        for key, data in [(workspace, b"The Meadow battery controller uses a cobalt filter."),
                          (other, b"The private station uses a silver reflector.")]:
            response = app.put(f"/api/workspaces/{key}/sources",
                               headers={"Content-Type": "application/octet-stream", "X-File-Name": "fixture.txt"},
                               content=data)
            response.raise_for_status()
        foreign_id = app.post(f"/api/workspaces/{other}/conversation",
                              json={"question": "What does the private station use?"}).json()["evidence"][0]["id"]
    tools = {
        "search_passages", "retrieve_chunks", "hybrid_search",
    }
    broker = gateway(["-m", "nexus.mcp_server", "--database", str(database), "--workspace", workspace],
                     tools, monkeypatch)

    async def check():
        assert {item["name"] for item in await broker.discover("fixture")} == tools
        question = {"query": "Which filter does the Meadow battery controller use?"}
        matches = (await broker.call("fixture", "search_passages", question))["structuredContent"]["result"]
        citation = matches[0]
        body = await broker.call("fixture", "retrieve_chunks", {"chunks": [citation["chunk_id"]]})
        assert "cobalt filter" in body["structuredContent"]["result"][0]["body"]
        with pytest.raises(GatewayError, match="allowlist"):
            await broker.call("fixture", "list_sources", {})
        with pytest.raises(GatewayError, match="rejected"):
            await broker.call("fixture", "retrieve_chunks", {"chunks": [citation["chunk_id"], foreign_id]})
        if SemanticSearch().available:
            broker.config.connectors["fixture"].timeout_seconds = 60
            hybrid = await broker.call("fixture", "hybrid_search", question)
            assert hybrid["structuredContent"]["result"][0]["chunk_id"] == citation["chunk_id"]

    asyncio.run(check())


def test_gateway_requires_a_read_only_tool_annotation(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    fixture = tmp_path / "connector.py"
    fixture.write_text(
        '''
import time

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("Test annotations")

@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def view() -> str:
    return "view"

@server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=True))
def remove() -> str:
    raise AssertionError("The gateway must never call this")

@server.tool()
def unspecified() -> str:
    raise AssertionError("The gateway must never call this")

@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def slow() -> str:
    time.sleep(5)
    return "finished"

server.run(transport="stdio")
''', encoding="utf-8",
    )
    broker = gateway([str(fixture)], {"view", "remove", "unspecified", "slow"}, monkeypatch)

    async def check():
        assert {item["name"] for item in await broker.discover("fixture")} == {"view", "slow"}
        for tool in ("remove", "unspecified"):
            with pytest.raises(GatewayError, match="approved read-only"):
                await broker.call("fixture", tool, {})
        broker.config.connectors["fixture"].timeout_seconds = 2
        with pytest.raises(GatewayError, match="time budget"):
            await broker.call("fixture", "slow", {})

    asyncio.run(check())
