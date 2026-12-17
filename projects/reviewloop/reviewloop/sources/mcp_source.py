"""Generic MCP client source: query any MCP server (Jira, Linear, Notion, Confluence, ...) for context.

config.yaml:
  sources:
    mcp:
      - name: linear
        command: npx
        args: ["-y", "some-linear-mcp-server"]
        env: {LINEAR_API_KEY: "${LINEAR_API_KEY}"}
        tools:
          - tool: search_issues
            args: {query: "{query}", limit: 5}
"""
from __future__ import annotations

import asyncio
import os
import re

from .base import SourceDoc


def _expand(value, query: str):
    if isinstance(value, str):
        value = value.replace("{query}", query)
        return re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand(v, query) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v, query) for v in value]
    return value


async def _query_server(server: dict, query: str) -> list[SourceDoc]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=server["command"], args=server.get("args") or [],
                                   env={**os.environ, **_expand(server.get("env") or {}, query)})
    out: list[SourceDoc] = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            for t in server.get("tools") or []:
                result = await session.call_tool(t["tool"], _expand(t.get("args") or {}, query))
                texts = [getattr(c, "text", "") for c in (result.content or []) if getattr(c, "text", None)]
                if texts:
                    out.append(SourceDoc("mcp", f"mcp:{server['name']}:{t['tool']}", f"{server['name']} · {t['tool']}",
                                         "\n".join(texts)[:12000], meta={"server": server["name"]}))
    return out


def gather_mcp(ws, query: str, timeout: float = 45.0) -> tuple[list[SourceDoc], list[str]]:
    servers = ws.get("sources.mcp") or []
    if not servers:
        return [], []
    try:
        import mcp  # noqa: F401
    except ImportError:
        return [], ["paket 'mcp' belum terpasang (pip install 'reviewloop[mcp]')"]
    docs, errors = [], []
    for s in servers:
        try:
            docs += asyncio.run(asyncio.wait_for(_query_server(s, query), timeout))
        except Exception as e:  # one broken server must not block the scan
            errors.append(f"MCP {s.get('name')}: {e}")
    return docs, errors
