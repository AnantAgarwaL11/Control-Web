"""Thin async wrapper around the chrome-devtools-mcp server (or any MCP stdio server).

Spawns the server as a subprocess at startup, holds a ClientSession for the lifetime
of the FastAPI app, and exposes list_tools / call_tool helpers.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _resolve_command(command: str) -> str:
    """On Windows, `npx`/`npm` are .cmd shims and Popen needs the full name."""
    if sys.platform == "win32" and command in {"npx", "npm"}:
        resolved = shutil.which(f"{command}.cmd") or shutil.which(command)
        if resolved:
            return resolved
    return command


class MCPBrowserClient:
    def __init__(self, command: str, args: list[str]) -> None:
        self.command = command
        self.args = args
        self.session: ClientSession | None = None
        self._exit_stack: AsyncExitStack | None = None
        self._tools_cache: list[dict[str, Any]] | None = None
        self._call_lock = asyncio.Lock()

    async def start(self) -> None:
        if self.session is not None:
            return
        self._exit_stack = AsyncExitStack()
        params = StdioServerParameters(
            command=_resolve_command(self.command),
            args=self.args,
            env=None,
        )
        read, write = await self._exit_stack.enter_async_context(stdio_client(params))
        self.session = await self._exit_stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        await self.list_tools(force_refresh=True)

    async def stop(self) -> None:
        if self._exit_stack is not None:
            try:
                await self._exit_stack.aclose()
            except Exception:
                # Subprocess may already be torn down; swallow to keep shutdown clean.
                pass
        self.session = None
        self._exit_stack = None
        self._tools_cache = None

    async def list_tools(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        if self.session is None:
            raise RuntimeError("MCP session not started")
        if self._tools_cache is not None and not force_refresh:
            return self._tools_cache
        resp = await self.session.list_tools()
        self._tools_cache = [
            {
                "name": t.name,
                "description": t.description or "",
                "input_schema": t.inputSchema or {"type": "object", "properties": {}},
            }
            for t in resp.tools
        ]
        return self._tools_cache

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.session is None:
            raise RuntimeError("MCP session not started")
        async with self._call_lock:
            result = await self.session.call_tool(name, arguments or {})
        return _serialize_result(result)


def _serialize_result(result: Any) -> dict[str, Any]:
    """Turn an MCP CallToolResult into plain JSON-friendly dicts."""
    blocks: list[dict[str, Any]] = []
    for c in result.content:
        kind = getattr(c, "type", None)
        if kind == "text":
            blocks.append({"type": "text", "text": c.text})
        elif kind == "image":
            blocks.append(
                {
                    "type": "image",
                    "mime_type": getattr(c, "mimeType", "image/png"),
                    "data": c.data,
                }
            )
        elif kind == "resource":
            res = getattr(c, "resource", None)
            blocks.append(
                {
                    "type": "resource",
                    "uri": getattr(res, "uri", None),
                    "mime_type": getattr(res, "mimeType", None),
                    "text": getattr(res, "text", None),
                }
            )
        else:
            blocks.append({"type": kind or "unknown", "raw": repr(c)})
    return {
        "is_error": bool(getattr(result, "isError", False)),
        "content": blocks,
    }
