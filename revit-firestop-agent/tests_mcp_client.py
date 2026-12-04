"""Smoke test: start mcp_server.py over stdio, list tools, call two of them."""
import asyncio, json, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    params = StdioServerParameters(command=sys.executable, args=["mcp_server.py"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            names = [t.name for t in (await s.list_tools()).tools]
            print("tools:", names)
            res = await s.call_tool("summarize_parameter", {"category": "Floors", "parameter": "Fire Rating", "group_by": "type"})
            d = json.loads(res.content[0].text)
            print("floors ok:", d["ok"], "groups:", d.get("groups"), "first:", d["rows"][0] if d.get("rows") else d)
            res = await s.call_tool("find_elements", {"category": "Floors", "where": [{"parameter": "Fire Rating", "op": "empty"}], "limit": 3})
            d = json.loads(res.content[0].text)
            print("floors without rating:", d.get("total"))

asyncio.run(main())
