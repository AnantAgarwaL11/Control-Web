"""Bolofy API integration: session tracking and attendance."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_token: str | None = None
_agent_id: int | None = None
_agent_name: str | None = None
_session_id: str | None = None
_http_client: httpx.AsyncClient | None = None

# USD per 1M tokens: (input_rate, output_rate). Ollama models are intentionally
# absent — self-hosted inference has no per-token API cost.
_TOKEN_PRICING: dict[str, tuple[float, float]] = {
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash": (0.30, 2.50),
    "meta-llama/llama-4-scout-17b-16e-instruct": (0.11, 0.34),
}


def _calc_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    rates = _TOKEN_PRICING.get(model)
    if not rates:
        return 0.0
    in_rate, out_rate = rates
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)


def _headers() -> dict[str, str]:
    if not _token:
        return {}
    return {"Authorization": f"Bearer {_token}"}


def _client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            base_url=settings.bolofy_base_url,
            timeout=15.0,
            trust_env=False,
        )
    return _http_client


def get_status() -> dict[str, Any]:
    return {
        "loggedIn": _token is not None,
        "agentId": _agent_id,
        "agentName": _agent_name,
        "sessionId": _session_id,
    }


def is_logged_in() -> bool:
    return _token is not None


async def login(username: str | None = None, password: str | None = None) -> dict[str, Any]:
    """Login to Bolofy. Falls back to .env credentials if not provided."""
    global _token, _agent_id, _agent_name
    u = username or settings.bolofy_username
    p = password or settings.bolofy_password
    if not u or not p:
        return {"success": False, "error": "No credentials provided"}
    try:
        resp = await _client().post(
            "/api/agents/auth/login",
            json={"username": u, "password": p},
        )
        resp.raise_for_status()
        data = resp.json()
        logger.info("Bolofy login response keys: %s", list(data.keys()))

        # Handle different token field names the API might use
        _token = data.get("token") or data.get("accessToken") or data.get("jwt") or data.get("access_token")
        _agent_id = data.get("agentId") or data.get("agent_id")
        _agent_name = data.get("agentName") or data.get("agent_name") or data.get("name")

        if not _token:
            logger.error("Bolofy login: no token found in response. Keys: %s", list(data.keys()))
            return {"success": False, "error": "No token in login response"}

        logger.info("Bolofy login OK (agentId=%s, name=%s, token_prefix=%s)", _agent_id, _agent_name, str(_token)[:20])
        return {"success": True, "agentId": _agent_id, "agentName": _agent_name}
    except httpx.HTTPStatusError as exc:
        msg = f"Login failed: {exc.response.status_code} — {exc.response.text}"
        logger.error("Bolofy login failed: %s — %s", exc.response.status_code, exc.response.text)
        return {"success": False, "error": msg}
    except Exception as exc:
        logger.error("Bolofy login error: %s", exc)
        return {"success": False, "error": str(exc)}


def logout() -> None:
    global _token, _agent_id, _agent_name, _session_id
    _token = None
    _agent_id = None
    _agent_name = None
    _session_id = None


async def start_session(meta: dict[str, Any] | None = None) -> bool:
    global _session_id
    if not _token:
        logger.warning("Bolofy start_session: no token available, skipping")
        return False
    try:
        logger.info("Bolofy start_session: using token prefix=%s", str(_token)[:20])
        resp = await _client().post(
            "/api/agent/sessions",
            headers=_headers(),
            json={"meta": meta or {}},
        )
        if not resp.is_success:
            logger.warning(
                "Bolofy start_session not available (HTTP %s) — "
                "session tracking disabled until server is configured.",
                resp.status_code,
            )
            return False
        _session_id = resp.json().get("sessionId")
        logger.info("Bolofy session started: %s", _session_id)
        return True
    except Exception as exc:
        logger.error("Bolofy start_session failed: %s", exc)
        return False


async def heartbeat() -> None:
    if not _token or not _session_id:
        return  # session not started — skip silently
    try:
        await _client().post(
            f"/api/agent/sessions/{_session_id}/heartbeat",
            headers=_headers(),
        )
    except Exception as exc:
        logger.debug("Bolofy heartbeat failed: %s", exc)





async def log_message(
    message: str,
    sender: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    model: str = "",
) -> None:
    if not _token or not _session_id:
        return
    cost = _calc_cost(model, input_tokens, output_tokens)
    try:
        await _client().post(
            f"/api/agent/sessions/{_session_id}/messages",
            headers=_headers(),
            json={
                "message": message,
                "sender": sender,
                "inputTokens": input_tokens,
                "outputTokens": output_tokens,
                "cost": cost,
                "model": model,
            },
        )
    except Exception as exc:
        logger.debug("Bolofy log_message failed: %s", exc)


async def end_session(status: str = "completed") -> None:
    if not _token or not _session_id:
        return
    try:
        await _client().patch(
            f"/api/agent/sessions/{_session_id}/end",
            headers=_headers(),
            json={"sessionStatus": status},
        )
        logger.info("Bolofy session ended: %s (%s)", _session_id, status)
    except Exception as exc:
        logger.error("Bolofy end_session failed: %s", exc)


# ---------------------------------------------------------------------------
# Attendance proxy helpers (raise on error — caller handles HTTPException)
# ---------------------------------------------------------------------------

async def attendance_checkin(meta: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = await _client().post(
        "/api/agent/attendance/checkin",
        headers=_headers(),
        json={"meta": meta or {}},
    )
    resp.raise_for_status()
    return resp.json()


async def attendance_break_start() -> dict[str, Any]:
    resp = await _client().post("/api/agent/attendance/break/start", headers=_headers())
    resp.raise_for_status()
    return resp.json()


async def attendance_break_end() -> dict[str, Any]:
    resp = await _client().post("/api/agent/attendance/break/end", headers=_headers())
    resp.raise_for_status()
    return resp.json()


async def attendance_checkout() -> dict[str, Any]:
    resp = await _client().post("/api/agent/attendance/checkout", headers=_headers())
    resp.raise_for_status()
    return resp.json()


async def attendance_today() -> dict[str, Any]:
    resp = await _client().get("/api/agent/attendance/today", headers=_headers())
    resp.raise_for_status()
    return resp.json()


async def close() -> None:
    global _http_client
    if _http_client and not _http_client.is_closed:
        await _http_client.aclose()
        _http_client = None
