"""Server-Sent Events broadcaster — push real-time events to all connected frontends."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncGenerator

# All active SSE subscriber queues
_subscribers: list[asyncio.Queue[dict[str, Any]]] = []


def broadcast(event: dict[str, Any]) -> None:
    """Push an event to every connected SSE client."""
    for q in _subscribers:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass


async def subscribe() -> AsyncGenerator[str, None]:
    """Yield SSE-formatted strings for as long as the client is connected."""
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=50)
    _subscribers.append(q)
    try:
        # Send a ping immediately so the client knows the connection is alive
        yield "data: {\"type\": \"connected\"}\n\n"
        while True:
            event = await asyncio.wait_for(q.get(), timeout=25)
            yield f"data: {json.dumps(event)}\n\n"
    except asyncio.TimeoutError:
        # Send a keepalive comment so the connection doesn't time out
        yield ": keepalive\n\n"
        # Re-enter the loop — handled by the caller retrying
    except asyncio.CancelledError:
        pass
    finally:
        try:
            _subscribers.remove(q)
        except ValueError:
            pass


async def subscribe_forever() -> AsyncGenerator[str, None]:
    """Keepalive loop — re-subscribes automatically after timeout pings."""
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=50)
    _subscribers.append(q)
    try:
        yield "data: {\"type\": \"connected\"}\n\n"
        while True:
            try:
                event = await asyncio.wait_for(q.get(), timeout=20)
                yield f"data: {json.dumps(event)}\n\n"
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
    except (asyncio.CancelledError, GeneratorExit):
        pass
    finally:
        try:
            _subscribers.remove(q)
        except ValueError:
            pass
