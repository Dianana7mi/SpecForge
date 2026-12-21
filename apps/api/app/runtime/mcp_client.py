import asyncio
from dataclasses import dataclass

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from app.config import settings
from app.runtime.schema_validator import ToolError


@dataclass(frozen=True)
class RemoteTool:
    server: str
    name: str
    scope: str
    schema: dict
    description: str

    @property
    def exposed_name(self) -> str:
        return f"mcp__{self.server}__{self.name}"


def parameters(server: str) -> StdioServerParameters:
    configuration = settings().mcp_servers.get(server)
    if configuration is None:
        raise ToolError("MCP_NOT_CONFIGURED", f"MCP server {server} is not configured")
    return StdioServerParameters(
        command=configuration["command"], args=configuration.get("args", []), env=configuration.get("env", {})
    )


async def discover(allowlist: list[dict]) -> dict[str, RemoteTool]:
    result = {}
    for server in sorted({item["server"] for item in allowlist}):
        allowed = {item["tool"]: item["scope"] for item in allowlist if item["server"] == server}
        async with asyncio.timeout(20):
            async with (
                stdio_client(parameters(server)) as (read, write),
                ClientSession(read, write) as connection,
            ):
                await connection.initialize()
                cursor = None
                for _ in range(10):
                    page = await connection.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
                    for tool in page.tools:
                        scope = allowed.get(tool.name)
                        if scope not in {"read_only", "mcp_mutate"}:
                            continue
                        schema = {**tool.input_schema, "additionalProperties": False}
                        remote = RemoteTool(
                            server, tool.name, scope, schema, (tool.description or tool.name)[:350]
                        )
                        if len(remote.exposed_name) > 64 or not all(
                            char.isascii() and (char.isalnum() or char in "_-")
                            for char in remote.exposed_name
                        ):
                            raise ToolError("MCP_INVALID_NAME", f"Cannot expose {remote.exposed_name!r}")
                        result[remote.exposed_name] = remote
                    cursor = page.next_cursor
                    if not cursor:
                        break
    return result


async def invoke(tool: RemoteTool, arguments: dict) -> dict:
    async with asyncio.timeout(20):
        async with (
            stdio_client(parameters(tool.server)) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(tool.name, arguments)
            payload = result.model_dump_json()
    return {
        "server": tool.server,
        "tool": tool.name,
        "is_error": result.is_error,
        "result_json": payload[:16000],
        "truncated": len(payload) > 16000,
    }
