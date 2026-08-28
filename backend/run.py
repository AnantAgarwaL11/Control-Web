import asyncio.proactor_events
import logging
import uvicorn

from app.config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s  %(name)s  %(message)s",
)


# On Windows the ProactorEventLoop raises ConnectionResetError when a client
# disconnects mid-stream. The error is purely cosmetic — requests complete fine.
# Patch the offending method to swallow it silently.
_orig_call_connection_lost = (
    asyncio.proactor_events._ProactorBasePipeTransport._call_connection_lost  # type: ignore[attr-defined]
)

def _patched_call_connection_lost(self, exc):  # type: ignore[override]
    try:
        _orig_call_connection_lost(self, exc)
    except ConnectionResetError:
        pass

asyncio.proactor_events._ProactorBasePipeTransport._call_connection_lost = (  # type: ignore[attr-defined]
    _patched_call_connection_lost
)


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
