"""MCP server (stdio) exposing the same atomic Revit tools as harness.py. Written for the mcp 2.x SDK.

Register with Claude Code:
    claude mcp add revit-firestop -- python C:\\Users\\AlejandroDuarteVendr\\Documents\\revit-firestop-agent\\mcp_server.py
"""
import json
import time
from pathlib import Path

import anyio
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

import tools

ROOT = Path(__file__).resolve().parent
session = tools.Session(ROOT / "runs" / (time.strftime("%Y%m%d-%H%M%S") + "-mcp"))


async def on_list_tools(ctx, params):
    return types.ListToolsResult(tools=[
        types.Tool(name=t["name"], description=t["description"], input_schema=t["input_schema"])
        for t in tools.TOOLS])


async def on_call_tool(ctx, params):
    # tool calls block on Revit, so run them off the event loop
    out = await anyio.to_thread.run_sync(session.call, params.name, params.arguments or {})
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(out, default=str))],
                                is_error=not out.get("ok", True))


server = Server("revit-firestop", version="0.1.0",
                instructions="Atomic, read-only Revit QA/QC tools for fire-stopping reviews of the open model.",
                on_list_tools=on_list_tools, on_call_tool=on_call_tool)


async def main():
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
