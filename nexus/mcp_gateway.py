"""Explicit, read-only MCP client for locally configured stdio connectors."""

import argparse
import asyncio
import json
import os
import sys
from builtins import ExceptionGroup
from pathlib import Path
from time import monotonic
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ToolName = Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_.-]+$")]
EnvironmentName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
MAX_ARGUMENT_BYTES = 16_384
MAX_RESULT_BYTES = 65_536
MAX_CONFIG_BYTES = 32_768


class GatewayError(RuntimeError):
    pass


class Connector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: Path
    cwd: Path
    args: list[str] = Field(default_factory=list, max_length=32)
    env_names: list[EnvironmentName] = Field(default_factory=list, max_length=12)
    allow_tools: set[ToolName] = Field(min_length=1, max_length=32)
    timeout_seconds: float = Field(default=20, ge=1, le=240)


class GatewayConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connectors: dict[ToolName, Connector] = Field(min_length=1, max_length=12)


class MCPGateway:
    def __init__(self, config: GatewayConfig):
        self.config = config

    async def discover(self, alias: str) -> list[dict]:
        result = await self._request(alias, None, {})
        return result["tools"]

    async def call(self, alias: str, tool: str, arguments: dict) -> dict:
        return await self._request(alias, tool, arguments)

    async def _request(self, alias: str, tool: str | None, arguments: dict) -> dict:
        connector = self.config.connectors.get(alias)
        if connector is None:
            raise GatewayError("Connector is unavailable in this gateway configuration.")
        if tool is not None and tool not in connector.allow_tools:
            raise GatewayError("This tool is outside the connector's allowlist.")
        try:
            size = len(json.dumps(arguments, allow_nan=False).encode()) if isinstance(arguments, dict) else -1
        except (TypeError, ValueError, RecursionError):
            raise GatewayError("Send a valid JSON object as tool arguments.") from None
        if not 0 <= size <= MAX_ARGUMENT_BYTES:
            raise GatewayError("Send a JSON object within the tool argument limit.")
        if (not connector.command.is_absolute() or not connector.command.is_file()
                or os.name == "nt" and connector.command.suffix.casefold() != ".exe"):
            raise GatewayError("Set an absolute path to the connector executable.")
        if not connector.cwd.is_absolute() or not connector.cwd.is_dir():
            raise GatewayError("Set the connector's absolute working directory.")
        try:
            from anyio import fail_after
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            from mcp.shared.exceptions import McpError
        except ImportError:
            raise GatewayError("Install requirements-mcp.txt to use the gateway.") from None
        environment = {key: os.environ[key] for key in connector.env_names if key in os.environ}
        if len(environment) != len(set(connector.env_names)):
            raise GatewayError("A configured connector environment variable is missing.")

        started = monotonic()
        outcome = "failed"
        params = StdioServerParameters(
            command=str(connector.command), args=connector.args, cwd=str(connector.cwd), env=environment,
        )
        try:
            errlog = await asyncio.to_thread(open, os.devnull, "w", encoding="utf-8")
            with fail_after(connector.timeout_seconds):
                with errlog:
                    async with stdio_client(params, errlog=errlog) as streams, ClientSession(*streams) as session:
                        await session.initialize()
                        available = {}
                        cursor = None
                        for _ in range(4):
                            page = await session.list_tools(cursor=cursor)
                            for entry in page.tools:
                                hint = entry.annotations
                                if (entry.name in connector.allow_tools and hint and hint.readOnlyHint is True
                                        and hint.destructiveHint is not True):
                                    available[entry.name] = entry
                            cursor = page.nextCursor
                            if cursor is None:
                                break
                        if tool is None:
                            output = {"tools": [entry.model_dump(mode="json", exclude_none=True)
                                                for entry in available.values()]}
                        elif tool in available:
                            response = await session.call_tool(tool, arguments)
                            output = response.model_dump(mode="json", exclude_none=True) if not response.isError else None
                        else:
                            output = None
            if output is None:
                raise GatewayError("The connector rejected the request or did not expose an approved read-only tool.")
            if len(json.dumps(output).encode()) > MAX_RESULT_BYTES:
                raise GatewayError("The connector response exceeds the gateway's output limit.")
            outcome = "succeeded"
            return output
        except GatewayError:
            raise
        except TimeoutError:
            outcome = "timed_out"
            raise GatewayError("The connector exceeded its time budget.") from None
        except (ExceptionGroup, McpError, OSError, RuntimeError, TypeError, ValueError):
            raise GatewayError("The MCP connector could not complete the request.") from None
        finally:
            print(json.dumps({
                "connector": alias, "tool": tool, "outcome": outcome,
                "elapsed_ms": round((monotonic() - started) * 1000),
            }), file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="Local connector configuration JSON.")
    parser.add_argument("--server", required=True, help="Configured connector alias.")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list", help="List approved read-only tools.")
    call = commands.add_parser("call", help="Call an approved tool, reading JSON arguments from stdin.")
    call.add_argument("tool")
    args = parser.parse_args()
    try:
        with args.config.open("rb") as file:
            data = file.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise GatewayError("Connector configuration is too large.")
        gateway = MCPGateway(GatewayConfig.model_validate_json(data.decode("utf-8-sig")))
        if args.action == "list":
            result = asyncio.run(gateway.discover(args.server))
        else:
            data = sys.stdin.buffer.read(MAX_ARGUMENT_BYTES + 1)
            if len(data) > MAX_ARGUMENT_BYTES:
                raise GatewayError("Tool arguments are too large.")
            result = asyncio.run(gateway.call(args.server, args.tool, json.loads(data.decode("utf-8-sig") or "{}")))
        print(json.dumps(result, indent=2))
    except (OSError, UnicodeError, ValidationError, json.JSONDecodeError, RecursionError):
        parser.exit(2, "Could not read connector configuration or JSON arguments.\n")
    except GatewayError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
