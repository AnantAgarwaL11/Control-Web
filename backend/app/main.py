"""FastAPI entry point."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import platform
import re
import tempfile
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import BrowserAgent
from app import bolofy
from app.config import save_persisted_settings, settings
from app import crud
from app import knowledge as kb
from app import events as ev
from app.notify import send_windows_toast
from app.database import get_db, init_db
from app.mcp_client import MCPBrowserClient
from app import scheduler as sched
from app import training as train_mod
from app import gmail as gmail_mod
from app import form_fill as form_mod
from app.step_normalizer import normalize_steps_light
from app.training import TrainingRecorder
from app.workflow_replay import (
    WorkflowReplayError,
    build_replay_fallback_prompt,
    build_run_summary,
    replay_structured_workflow,
)


mcp_client = MCPBrowserClient(
    command=settings.mcp_command,
    args=settings.mcp_args + settings.mcp_extra_args,
)

# TrainingRecorder no longer needs MCP — steps come from the Chrome extension
recorder = TrainingRecorder()

# In-memory live-progress tracker for in-flight workflow runs, keyed by workflow id.
_run_progress: dict[str, dict[str, Any]] = {}

log = logging.getLogger("webcontrol")


_BOLOFY_HEARTBEAT_INTERVAL_SECONDS = 120


async def _bolofy_heartbeat_loop() -> None:
    while True:
        await asyncio.sleep(_BOLOFY_HEARTBEAT_INTERVAL_SECONDS)
        await bolofy.heartbeat()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    await mcp_client.start()
    sched.set_mcp(mcp_client)
    sched.start()

    bolofy_heartbeat_task: asyncio.Task | None = None
    login_result = await bolofy.login()
    if login_result.get("success"):
        await bolofy.start_session({"appVersion": app.version, "os": f"{platform.system()} {platform.release()}"})
        bolofy_heartbeat_task = asyncio.create_task(_bolofy_heartbeat_loop())

    try:
        yield
    finally:
        if bolofy_heartbeat_task:
            bolofy_heartbeat_task.cancel()
        await bolofy.end_session("completed")
        await bolofy.close()
        sched.stop()
        await mcp_client.stop()


app = FastAPI(
    title="Web Control Backend",
    description="REST wrapper around an MCP browser server (default: chrome-devtools-mcp).",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    # Include chrome-extension:// so the extension background script can POST
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "chrome-extension://*",
    ],
    allow_origin_regex=r"chrome-extension://.*",
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Agent factory — picks Groq or Gemini based on AI_PROVIDER env var
# ---------------------------------------------------------------------------

def _provider_chain() -> list[str]:
    """Primary provider first, then fallback, then Gemini if configured."""
    chain: list[str] = []
    for p in (settings.ai_provider, settings.ai_fallback_provider):
        key = (p or "").strip().lower()
        if key and key not in chain:
            chain.append(key)
    if settings.gemini_api_key and "gemini" not in chain:
        chain.append("gemini")
    return chain or (["gemini"] if settings.gemini_api_key else ["groq"])


async def _ollama_reachable() -> bool:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            return resp.is_success
    except Exception:
        return False


async def _ollama_can_infer() -> bool:
    """Quick inference ping — /api/tags can succeed while model is OOM."""
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": settings.ollama_model,
                    "messages": [{"role": "user", "content": "reply ok"}],
                    "stream": False,
                },
            )
            return resp.is_success
    except Exception:
        return False


async def _active_providers() -> list[str]:
    """Skip Ollama when VPS is down or model cannot load (OOM)."""
    chain = _provider_chain()
    if "ollama" in chain:
        if not await _ollama_reachable():
            log.warning(
                "Ollama unreachable at %s — skipping, using: %s",
                settings.ollama_base_url,
                [p for p in chain if p != "ollama"],
            )
            chain = [p for p in chain if p != "ollama"]
        elif not await _ollama_can_infer():
            log.warning(
                "Ollama is up but model %s cannot infer (likely OOM) — skipping Ollama, using: %s",
                settings.ollama_model,
                [p for p in chain if p != "ollama"],
            )
            chain = [p for p in chain if p != "ollama"]
    return chain


def _is_retryable_provider_error(exc: Exception) -> bool:
    err = str(exc).lower()
    if isinstance(exc, HTTPException) and exc.status_code not in (503, 502, 504, 429):
        return False
    signals = (
        "connecterror", "connection attempts failed", "connection refused",
        "ollama unavailable", "cannot reach ollama", "memory", "oom",
        "model failed to load", "server error", "timeout", "503", "502",
        "429", "rate limit", "resource_exhausted",
    )
    return any(s in err or s in type(exc).__name__.lower() for s in signals)


def _model_for_provider(provider: str) -> str:
    if provider == "groq":
        return settings.groq_model
    if provider == "ollama":
        return settings.ollama_model
    return settings.gemini_model


def _make_agent(max_iterations: int | None = None, provider: str | None = None) -> Any:
    iters = max_iterations or settings.max_agent_iterations
    provider = (provider or settings.ai_provider).lower()
    if provider == "groq":
        if not settings.groq_api_key:
            raise HTTPException(status_code=400, detail="GROQ_API_KEY is not set.")
        from app.groq_agent import GroqAgent
        return GroqAgent(mcp=mcp_client, api_key=settings.groq_api_key, model=settings.groq_model, max_iterations=iters)
    elif provider == "ollama":
        from app.ollama_agent import OllamaAgent
        return OllamaAgent(mcp=mcp_client, base_url=settings.ollama_base_url, model=settings.ollama_model, max_iterations=iters)
    else:
        if not settings.gemini_api_key:
            raise HTTPException(status_code=400, detail="GEMINI_API_KEY is not set.")
        from google import genai
        client = genai.Client(api_key=settings.gemini_api_key)
        return BrowserAgent(mcp=mcp_client, client=client, model=settings.gemini_model, max_iterations=iters)


# Plain conversational messages (greetings, thanks, small talk) don't need the
# ~35 browser-tool definitions attached to every call — that's ~6k tokens of
# fixed overhead for a message that will never call a tool. Match conservatively:
# only well-known chitchat phrases, never short-but-ambiguous task-like text.
_CHITCHAT_RE = re.compile(
    r"^((hi+|hello+|hey+|yo|sup|howdy)( there)?|"
    r"good\s*(morning|afternoon|evening|night)|"
    r"thanks?( you)?( so much| a lot)?|thank you( very much)?|"
    r"ok(ay)?|cool|nice|great|got it|sounds good|perfect|awesome|"
    r"bye|goodbye|see you( later)?|"
    r"how are you( doing)?|how('s| is) it going|"
    r"who are you|what('s| is) your name|"
    r"what can you do|what do you do|help)[\s!.?]*$",
    re.IGNORECASE,
)

_CHITCHAT_SYSTEM_PROMPT = (
    "You are Web Control, a friendly browser-automation assistant. The user just sent "
    "a casual conversational message (greeting, thanks, small talk) with no browser task in it. "
    "Reply briefly and naturally in plain text. Don't mention tools, browsers, or actions "
    "you could take unless they ask what you can do."
)


def _is_chitchat(text: str) -> bool:
    return bool(_CHITCHAT_RE.match(text.strip()))


async def _run_chitchat(prompt: str) -> dict[str, Any] | None:
    """Cheap tool-free reply for plain conversational messages. Returns None on
    failure so the caller can fall back to the normal tool-equipped agent."""
    try:
        answer = await _run_text_completion(prompt, _CHITCHAT_SYSTEM_PROMPT)
    except Exception as e:
        log.warning("Chitchat fast-path failed (%s) — falling back to full agent", e)
        return None
    providers = await _active_providers()
    provider = providers[0] if providers else "gemini"
    result: dict[str, Any] = {
        "answer": answer,
        "iterations": 1,
        "stop_reason": "chitchat",
        "trace": [],
        "screenshots": [],
        "scheduled_task": None,
        "needs_input": None,
        "tokens": {"input": 0, "output": 0, "total": 0},
        "ok": True,
        "provider_used": provider,
    }
    await bolofy.log_message(answer, "assistant", input_tokens=0, output_tokens=0, model=_model_for_provider(provider))
    return result


async def _run_agent(
    prompt: str,
    system_prompt: str | None = None,
    history: list | None = None,
    max_iterations: int | None = None,
) -> dict[str, Any]:
    if _is_chitchat(prompt):
        chitchat_result = await _run_chitchat(prompt)
        if chitchat_result is not None:
            return chitchat_result

    providers = await _active_providers()
    log.info("Agent run — provider chain: %s", " → ".join(providers))
    last_err: Exception | None = None

    for i, provider in enumerate(providers):
        try:
            log.info("Agent run — trying provider: %s", provider)
            agent = _make_agent(max_iterations=max_iterations, provider=provider)
            result = await agent.run(prompt, system_prompt=system_prompt, history=history)
            result["ok"] = True
            result["provider_used"] = provider
            if i > 0:
                result["fallback_from"] = providers[0]
                log.info("Agent run succeeded via fallback provider: %s (after %s failed)", provider, providers[0])
            else:
                log.info("Agent run succeeded via: %s", provider)
            tokens = result.get("tokens") or {}
            await bolofy.log_message(
                result.get("answer", ""),
                "assistant",
                input_tokens=tokens.get("input", 0),
                output_tokens=tokens.get("output", 0),
                model=_model_for_provider(provider),
            )
            return result
        except HTTPException:
            raise
        except Exception as e:
            last_err = e
            if i < len(providers) - 1 and _is_retryable_provider_error(e):
                log.warning(
                    "Provider %s failed (%s: %s) — falling back to %s",
                    provider, type(e).__name__, str(e)[:200], providers[i + 1],
                )
                continue
            err = str(e)
            if "429" in err or "rate limit" in err.lower():
                raise HTTPException(
                    status_code=429,
                    detail=(
                        "AI rate limit reached (Groq/Gemini). Wait a minute and retry, "
                        "or set AI_PROVIDER=gemini in .env. "
                        f"Last error: {err[:200]}"
                    ),
                ) from e
            if _is_retryable_provider_error(e):
                tried = ", ".join(providers)
                raise HTTPException(
                    status_code=503,
                    detail=(
                        f"All AI providers failed ({tried}). Last error: {type(e).__name__}: {err[:200]}"
                    ),
                ) from e
            raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {err}") from e

    raise HTTPException(status_code=503, detail=f"Agent failed: {last_err}") from last_err


# ---------------------------------------------------------------------------
# Tool-free text completion — used for ai_prompt valueMode resolution.
# Deliberately does NOT take an mcp client and registers no tools: it must
# never be able to drive the browser, unlike _run_agent above.
# ---------------------------------------------------------------------------

async def _complete_text_groq(prompt: str, system_prompt: str) -> str:
    if not settings.groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not set.")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            json={
                "model": settings.groq_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.7,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"] or ""


async def _complete_text_gemini(prompt: str, system_prompt: str) -> str:
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=settings.gemini_api_key)
    response = await asyncio.to_thread(
        client.models.generate_content,
        model=settings.gemini_model,
        contents=prompt,
        config=types.GenerateContentConfig(system_instruction=system_prompt),
    )
    return response.text or ""


async def _complete_text_ollama(prompt: str, system_prompt: str) -> str:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{settings.ollama_base_url.rstrip('/')}/api/chat",
            json={
                "model": settings.ollama_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return (data.get("message") or {}).get("content") or ""


_TEXT_COMPLETION_BY_PROVIDER = {
    "groq": _complete_text_groq,
    "gemini": _complete_text_gemini,
    "ollama": _complete_text_ollama,
}


async def _run_text_completion(prompt: str, system_prompt: str) -> str:
    """Single tool-free text completion, with the same provider fallback chain
    _run_agent uses. Raises RuntimeError if every provider fails or returns
    nothing usable."""
    providers = await _active_providers()
    last_err: Exception | None = None
    for i, provider in enumerate(providers):
        fn = _TEXT_COMPLETION_BY_PROVIDER.get(provider)
        if not fn:
            continue
        try:
            text = (await fn(prompt, system_prompt)).strip()
            if text:
                return text
            last_err = RuntimeError(f"{provider} returned an empty response")
        except Exception as e:
            last_err = e
            if i < len(providers) - 1 and _is_retryable_provider_error(e):
                continue
    raise RuntimeError(f"AI value generation failed: {last_err}")


def _wrap_workflow_prompt(wf: dict[str, Any]) -> str:
    """Format saved workflow for the browser agent."""
    prompt = wf.get("prompt", "")
    label = wf.get("label", "Workflow")
    goal = wf.get("goal", "")
    return (
        f"Execute this saved browser workflow: {label}\n"
        f"Goal: {goal or 'Complete the steps below'}\n\n"
        f"{prompt}\n\n"
        "Rules:\n"
        "- Open START URL in a new tab using new_page\n"
        "- Use take_snapshot after each navigation\n"
        "- Fill fields with EXACT values shown\n"
        "- If reCAPTCHA appears, call request_captcha_solve\n"
        "- Report what you completed when done"
    )


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class ToolCallRequest(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)


class AgentRequest(BaseModel):
    prompt: str
    system_prompt: str | None = None
    max_iterations: int | None = Field(default=None, ge=1, le=100)


class SendMessageRequest(BaseModel):
    content: str
    max_iterations: int | None = Field(default=None, ge=1, le=100)


class TaskCreateRequest(BaseModel):
    prompt: str
    label: str = ""
    schedule_type: str = Field(..., pattern="^(once|daily|cron)$")
    run_at: str | None = None
    cron_expr: str | None = None
    timezone: str = "Asia/Kolkata"


class SettingsPatchRequest(BaseModel):
    gemini_model: str | None = None
    max_agent_iterations: int | None = Field(default=None, ge=1, le=100)
    gemini_api_key: str | None = None
    ai_provider: str | None = None
    groq_model: str | None = None
    groq_api_key: str | None = None
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    ollama_vision_model: str | None = None


class TrainActionRequest(BaseModel):
    """Payload sent by the Chrome extension on each user action."""
    id: str = ""
    action: str = ""
    type: str = ""                     # click | fill | enter | select | navigation | submit
    url: str = ""
    label: str = ""
    text: str = ""
    value: str = ""
    valueMode: str = ""
    checked: bool | None = None
    selector: str = ""
    selectorType: str = ""
    selectorAlternates: list[str] = Field(default_factory=list)
    selectorFailed: bool = False
    selectorConfidence: str = ""
    mergeWithPrevious: bool = False
    tag: str = ""
    role: str = ""
    framePath: list[str] = Field(default_factory=list)
    sensitive: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    screenshot: str = ""              # base64 PNG, fallback only
    screenshotReason: str = ""
    timestamp: int = 0                # epoch ms


class TrainSaveRequest(BaseModel):
    label: str
    goal: str = ""
    prompt: str                        # the (possibly edited) LLM-generated prompt


class TrainGenerateRequest(BaseModel):
    label: str = ""
    goal: str = ""


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "webcontrol-backend",
        "mcp_connected": mcp_client.session is not None,
        "ai_provider": settings.ai_provider,
        "model": settings.groq_model if settings.ai_provider.lower() == "groq" else settings.gemini_model,
        "gemini_configured": bool(settings.gemini_api_key),
        "groq_configured": bool(settings.groq_api_key),
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@app.get("/api/events")
async def sse_stream():
    return StreamingResponse(
        ev.subscribe_forever(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/tools")
async def list_tools() -> dict[str, Any]:
    tools = await mcp_client.list_tools()
    return {"count": len(tools), "tools": tools}


@app.post("/api/tools/{name}")
async def call_tool(name: str, body: ToolCallRequest) -> dict[str, Any]:
    tools = await mcp_client.list_tools()
    if not any(t["name"] == name for t in tools):
        raise HTTPException(status_code=404, detail=f"Unknown tool: {name}")
    try:
        return await mcp_client.call_tool(name, body.arguments)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}") from e


# ---------------------------------------------------------------------------
# Agent (standalone, no conversation persistence)
# ---------------------------------------------------------------------------

@app.post("/api/agent")
async def run_agent(body: AgentRequest) -> dict[str, Any]:
    return await _run_agent(body.prompt, body.system_prompt, max_iterations=body.max_iterations)


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

@app.get("/api/conversations")
async def conversations_list(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    convs = await crud.list_conversations(db)
    return {"conversations": convs}


@app.post("/api/conversations")
async def conversations_create(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    conv = await crud.create_conversation(db)
    return {"id": conv.id, "title": conv.title, "created_at": conv.created_at.isoformat() if conv.created_at else None}


@app.get("/api/conversations/{conv_id}")
async def conversations_get(conv_id: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    conv = await crud.get_conversation(db, conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return crud.conversation_to_dict(conv)


@app.delete("/api/conversations/{conv_id}")
async def conversations_delete(conv_id: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    if not await crud.delete_conversation(db, conv_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"deleted": True}


@app.post("/api/conversations/{conv_id}/messages")
async def conversations_send(
    conv_id: str,
    body: SendMessageRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    conv = await crud.get_conversation(db, conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    history = [{"role": m.role, "content": m.content} for m in conv.messages if m.content]
    user_msg = await crud.add_message(db, conv_id, "user", body.content)

    if not conv.title:
        await crud.update_conversation_title(db, conv_id, body.content[:80])

    result = await _run_agent(body.content, history=history, max_iterations=body.max_iterations)

    needs_input = result.get("needs_input")
    captcha = result.get("captcha")
    assistant_msg = await crud.add_message(
        db, conv_id, "assistant",
        result.get("answer", ""),
        screenshots=result.get("screenshots", []),
        tokens=result.get("tokens"),
        trace=result.get("trace", []),
        scheduled_task=result.get("scheduled_task"),
        needs_input=needs_input,
    )

    if needs_input:
        field_names = ", ".join(f["field_name"] for f in needs_input)
        count = len(needs_input)
        field_word = "field" if count == 1 else "fields"
        send_windows_toast(
            title=f"⏸ Web Control paused — {count} {field_word} needed",
            message=f"Missing: {field_names}\nClick to answer and continue the task.",
            fields=needs_input,
        )
        ev.broadcast({"type": "needs_input", "conversation_id": conv_id, "fields": needs_input, "message_id": assistant_msg.id})

    if captcha:
        ev.broadcast({"type": "captcha", "conversation_id": conv_id, "instruction": captcha["instruction"], "captcha_type": captcha["captcha_type"]})

    return {"user_message": crud.message_to_dict(user_msg), "assistant_message": crud.message_to_dict(assistant_msg)}


# ---------------------------------------------------------------------------
# Knowledge base
# ---------------------------------------------------------------------------

@app.get("/api/knowledge")
async def knowledge_get() -> dict[str, Any]:
    return kb.load()


@app.put("/api/knowledge")
async def knowledge_put(body: dict[str, Any]) -> dict[str, Any]:
    kb.save(body)
    return {"updated": True}


@app.patch("/api/knowledge/entry")
async def knowledge_upsert(body: dict[str, str]) -> dict[str, Any]:
    key = body.get("key", "")
    value = body.get("value", "")
    if not key:
        raise HTTPException(status_code=422, detail="key is required")
    kb.upsert(key, value)
    return {"updated": True, "key": key, "value": value}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@app.get("/api/settings")
async def settings_get() -> dict[str, Any]:
    tools = await mcp_client.list_tools()
    return {
        "ai_provider": settings.ai_provider,
        "gemini_model": settings.gemini_model,
        "groq_model": settings.groq_model,
        "max_agent_iterations": settings.max_agent_iterations,
        "gemini_api_key_set": bool(settings.gemini_api_key),
        "groq_api_key_set": bool(settings.groq_api_key),
        "mcp_connected": mcp_client.session is not None,
        "tools": [{"name": t["name"], "description": t["description"]} for t in tools],
    }


@app.patch("/api/settings")
async def settings_patch(body: SettingsPatchRequest) -> dict[str, Any]:
    applied: dict[str, Any] = {}
    if body.gemini_model:
        settings.gemini_model = body.gemini_model
        applied["gemini_model"] = body.gemini_model
    if body.max_agent_iterations:
        settings.max_agent_iterations = body.max_agent_iterations
        applied["max_agent_iterations"] = body.max_agent_iterations
    if body.gemini_api_key is not None:
        settings.gemini_api_key = body.gemini_api_key
        applied["gemini_api_key"] = body.gemini_api_key
    if body.ai_provider is not None:
        settings.ai_provider = body.ai_provider
        applied["ai_provider"] = body.ai_provider
    if body.groq_model:
        settings.groq_model = body.groq_model
        applied["groq_model"] = body.groq_model
    if body.groq_api_key is not None:
        settings.groq_api_key = body.groq_api_key
        applied["groq_api_key"] = body.groq_api_key
    if body.ollama_base_url is not None:
        settings.ollama_base_url = body.ollama_base_url
        applied["ollama_base_url"] = body.ollama_base_url
    if body.ollama_model is not None:
        settings.ollama_model = body.ollama_model
        applied["ollama_model"] = body.ollama_model
    if body.ollama_vision_model is not None:
        settings.ollama_vision_model = body.ollama_vision_model
        applied["ollama_vision_model"] = body.ollama_vision_model
    if applied:
        save_persisted_settings(applied)
    return {"updated": True}


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

@app.get("/api/scheduler/tasks")
async def scheduler_list() -> dict[str, Any]:
    return {"tasks": sched.list_tasks()}


@app.post("/api/scheduler/tasks")
async def scheduler_create(body: TaskCreateRequest) -> dict[str, Any]:
    if body.schedule_type == "once" and not body.run_at:
        raise HTTPException(status_code=422, detail="run_at required for once")
    if body.schedule_type == "daily" and not body.run_at:
        raise HTTPException(status_code=422, detail="run_at (HH:MM) required for daily")
    if body.schedule_type == "cron" and not body.cron_expr:
        raise HTTPException(status_code=422, detail="cron_expr required for cron")
    try:
        return sched.create_task(
            prompt=body.prompt, schedule_type=body.schedule_type,
            run_at=body.run_at, cron_expr=body.cron_expr,
            timezone=body.timezone, label=body.label,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/scheduler/tasks/{task_id}")
async def scheduler_get(task_id: str) -> dict[str, Any]:
    task = sched.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.delete("/api/scheduler/tasks/{task_id}")
async def scheduler_delete(task_id: str) -> dict[str, Any]:
    if not sched.delete_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    return {"deleted": True}


@app.post("/api/scheduler/tasks/{task_id}/run")
async def scheduler_run_now(task_id: str) -> dict[str, Any]:
    if not sched.get_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    await sched.run_task_now(task_id)
    return sched.get_task(task_id) or {}


# ---------------------------------------------------------------------------
# Training / Workflow Recorder
# ---------------------------------------------------------------------------

@app.post("/api/train/start")
async def train_start() -> dict[str, Any]:
    """Start a new recording session. Tell the Chrome extension to begin capturing."""
    return recorder.start()


@app.post("/api/train/stop")
async def train_stop() -> dict[str, Any]:
    """Stop recording. Extension flushes pending fills; brief grace for in-flight POSTs."""
    import asyncio
    result = recorder.stop()
    await asyncio.sleep(1.5)
    return {**result, "stepCount": len(recorder.steps)}


@app.get("/api/train/status")
async def train_status() -> dict[str, Any]:
    return recorder.status()


@app.post("/api/train/action")
async def train_action(body: TrainActionRequest) -> dict[str, Any]:
    """
    Receives a single user action from the Chrome extension background script.
    Normal actions are structured JSON only; screenshots are stored only when
    an explicit fallback capture is posted.
    """
    if not recorder.recording:
        return {"ignored": True, "reason": "not_recording"}
    action = body.action or body.type or "unknown"
    recorder.add_step({
        "event": {
            "id": body.id,
            "action": action,
            "type": action,
            "url": body.url,
            "label": body.label,
            "text": body.text,
            "value": body.value,
            "valueMode": body.valueMode,
            "checked": body.checked,
            "selector": body.selector,
            "selectorType": body.selectorType,
            "selectorAlternates": body.selectorAlternates,
            "selectorFailed": body.selectorFailed,
            "selectorConfidence": body.selectorConfidence,
            "mergeWithPrevious": body.mergeWithPrevious,
            "tag": body.tag,
            "role": body.role,
            "framePath": body.framePath,
            "sensitive": body.sensitive,
            "metadata": body.metadata,
            "screenshotReason": body.screenshotReason,
            "timestamp": body.timestamp,
        },
        "screenshot": body.screenshot,
    })
    return {"ok": True, **recorder.status()}


class CheckpointRequest(BaseModel):
    actionId: str
    region: dict[str, float]
    referenceImage: str


@app.post("/api/train/checkpoint")
async def train_add_checkpoint(body: CheckpointRequest) -> dict[str, Any]:
    """Attach a checkpoint snip to a step in the current in-progress recording."""
    checkpoint = {
        "id": f"cp-{uuid.uuid4().hex[:8]}",
        "region": body.region,
        "referenceImage": body.referenceImage,
        "timing": "before",
    }
    if not recorder.add_checkpoint(body.actionId, checkpoint):
        raise HTTPException(status_code=404, detail="Step not found in current recording")
    return {"ok": True, "checkpoint": checkpoint}


@app.post("/api/train/actions/batch")
async def train_actions_batch(actions: list[TrainActionRequest]) -> dict[str, Any]:
    if not recorder.recording:
        return {"ignored": True, "reason": "not_recording"}
    for action_body in actions:
        action = action_body.action or action_body.type or "unknown"
        recorder.add_step({
            "event": {
                "id": action_body.id,
                "action": action,
                "type": action,
                "url": action_body.url,
                "label": action_body.label,
                "text": action_body.text,
                "value": action_body.value,
                "valueMode": action_body.valueMode,
                "checked": action_body.checked,
                "selector": action_body.selector,
                "selectorType": action_body.selectorType,
                "selectorAlternates": action_body.selectorAlternates,
                "selectorFailed": action_body.selectorFailed,
                "selectorConfidence": action_body.selectorConfidence,
                "mergeWithPrevious": action_body.mergeWithPrevious,
                "tag": action_body.tag,
                "role": action_body.role,
                "framePath": action_body.framePath,
                "sensitive": action_body.sensitive,
                "metadata": action_body.metadata,
                "screenshotReason": action_body.screenshotReason,
                "timestamp": action_body.timestamp,
            },
            "screenshot": action_body.screenshot,
        })
    return {"ok": True, **recorder.status()}


@app.post("/api/train/generate-prompt")
async def train_generate_prompt(body: TrainGenerateRequest | None = None) -> dict[str, Any]:
    """
    Converts structured action history into a compact reusable workflow prompt.
    This is text/action-first and does not send screenshots to a vision model.
    """
    raw_steps = recorder.get_steps()
    if not raw_steps:
        raise HTTPException(status_code=422, detail="No steps recorded yet.")

    req = body or TrainGenerateRequest()
    label = req.label.strip()
    goal = req.goal.strip()
    workflow = recorder.build_workflow(label, goal)
    if not workflow["actions"]:
        light_steps, _ = normalize_steps_light(raw_steps)
        if not light_steps:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        f"No usable actions ({len(raw_steps)} raw captured). "
                        "After clicking Start, switch to a target website tab and perform actions there."
                    ),
                    "rawStepCount": len(raw_steps),
                    "fallbackPrompt": workflow.get("description", ""),
                },
            )

    return {
        "prompt": workflow["prompt"],
        "description": workflow["description"],
        "llmPrompt": workflow["llmPrompt"],
        "workflow": workflow,
        "variables": workflow["variables"],
        "actions": workflow["actions"],
        "stepCount": workflow["stepCount"],
        "actionCount": workflow["actionCount"],
        "rawStepCount": workflow["rawStepCount"],
        "droppedSteps": workflow["droppedSteps"],
        "startUrl": workflow["startUrl"],
        "screenshotCount": workflow["screenshotCount"],
        "selectorFallbackCount": workflow["selectorFallbackCount"],
        "providerUsed": "rules",
        "fallback": False,
        "warning": "Generated from structured browser actions. Screenshots were not sent to a vision model.",
    }


@app.post("/api/train/generate-workflow")
async def train_generate_workflow(body: TrainGenerateRequest | None = None) -> dict[str, Any]:
    return await train_generate_prompt(body)


@app.get("/api/train/steps")
async def train_steps() -> dict[str, Any]:
    """Return recorded actions for preview before/after generation."""
    steps, norm_meta = recorder.get_cleaned_steps()
    if not steps:
        steps, norm_meta = normalize_steps_light(recorder.get_steps())
    if not steps:
        raise HTTPException(status_code=404, detail="No recorded steps available.")
    preview = []
    for i, step in enumerate(steps):
        evt = step.get("event", {})
        ss = step.get("screenshot") or ""
        preview.append({
            "index": i,
            "event": evt,
            "action": evt,
            "timestamp": step.get("timestamp"),
            "hasScreenshot": bool(ss),
            "screenshot": ss,
            "screenshotReason": evt.get("screenshotReason") or step.get("screenshotReason") or "",
        })
    return {
        "stepCount": len(steps),
        "actionCount": len(preview),
        "rawStepCount": norm_meta.get("rawCount", 0),
        "startUrl": norm_meta.get("startUrl", ""),
        "screenshotCount": norm_meta.get("fallbackScreenshotCount", recorder.status().get("screenshotCount", 0)),
        "selectorFallbackCount": norm_meta.get("selectorFallbackCount", 0),
        "steps": preview,
    }


@app.post("/api/train/save")
async def train_save(body: TrainSaveRequest) -> dict[str, Any]:
    """
    Saves the workflow with the user-approved (and possibly edited) prompt.
    """
    if not body.label.strip():
        raise HTTPException(status_code=422, detail="label is required")
    if not body.prompt.strip():
        raise HTTPException(status_code=422, detail="prompt is required")
    workflow = recorder.save_workflow(
        label=body.label.strip(),
        goal=body.goal.strip(),
        prompt=body.prompt.strip(),
    )
    return {"workflow": workflow}


@app.get("/api/train/workflows")
async def train_list_workflows() -> dict[str, Any]:
    return {"workflows": train_mod.list_workflows()}


@app.delete("/api/train/workflows/{wf_id}")
async def train_delete_workflow(wf_id: str) -> dict[str, Any]:
    if not train_mod.delete_workflow(wf_id):
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"deleted": True}


@app.patch("/api/train/workflows/{wf_id}")
async def train_update_workflow(wf_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Update a workflow's prompt."""
    prompt = body.get("prompt", "").strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="Prompt cannot be empty")

    if not train_mod.update_workflow(wf_id, {"prompt": prompt}):
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"updated": True}


class ActionUpdateRequest(BaseModel):
    selector: str | None = None
    selectorAlternates: list[str] | None = None
    value: str | None = None
    valueMode: str | None = None
    label: str | None = None
    sensitive: bool | None = None


@app.patch("/api/train/workflows/{wf_id}/actions/{action_id}")
async def train_update_action(wf_id: str, action_id: str, body: ActionUpdateRequest) -> dict[str, Any]:
    """Edit a single recorded action (selector/value/label). Resets its status to 'untested'."""
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=422, detail="No fields to update")
    updated = train_mod.update_action(wf_id, action_id, updates)
    if updated is None:
        raise HTTPException(status_code=404, detail="Workflow or action not found")
    return {"updated": True, "workflow": updated}


@app.delete("/api/train/workflows/{wf_id}/actions/{action_id}")
async def train_delete_action(wf_id: str, action_id: str) -> dict[str, Any]:
    """Remove a single recorded action from a saved workflow."""
    updated = train_mod.delete_action(wf_id, action_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Workflow or action not found")
    return {"deleted": True, "workflow": updated}


class ActionMoveRequest(BaseModel):
    direction: str


class EmailSendRequest(BaseModel):
    to: str
    subject: str
    body: str
    reply_to_message_id: str | None = None


class EmailAIReplyRequest(BaseModel):
    message_id: str | None = None
    prompt: str
    tone: str = "Professional"


class EmailAISummarizeRequest(BaseModel):
    message_id: str


@app.post("/api/train/workflows/{wf_id}/actions/{action_id}/move")
async def train_move_action(wf_id: str, action_id: str, body: ActionMoveRequest) -> dict[str, Any]:
    """Swap a recorded action with its previous/next neighbor to reorder steps."""
    if body.direction not in ("up", "down"):
        raise HTTPException(status_code=422, detail="direction must be 'up' or 'down'")
    updated = train_mod.move_action(wf_id, action_id, body.direction)
    if updated is None:
        raise HTTPException(status_code=404, detail="Workflow or action not found")
    return {"moved": True, "workflow": updated}


class CheckpointSetRequest(BaseModel):
    region: dict[str, float]
    referenceImage: str


@app.put("/api/train/workflows/{wf_id}/actions/{action_id}/checkpoint")
async def train_set_checkpoint(wf_id: str, action_id: str, body: CheckpointSetRequest) -> dict[str, Any]:
    """Add or replace the checkpoint on a saved workflow's step."""
    checkpoint = {
        "id": f"cp-{uuid.uuid4().hex[:8]}",
        "region": body.region,
        "referenceImage": body.referenceImage,
        "timing": "before",
    }
    updated = train_mod.set_checkpoint(wf_id, action_id, checkpoint)
    if updated is None:
        raise HTTPException(status_code=404, detail="Workflow or action not found")
    return {"updated": True, "workflow": updated}


@app.delete("/api/train/workflows/{wf_id}/actions/{action_id}/checkpoint")
async def train_delete_checkpoint(wf_id: str, action_id: str) -> dict[str, Any]:
    """Remove the checkpoint from a saved workflow's step (keeps the step itself)."""
    updated = train_mod.remove_checkpoint(wf_id, action_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Workflow or action not found")
    return {"updated": True, "workflow": updated}


@app.post("/api/train/workflows/{wf_id}/run")
async def train_run_workflow(wf_id: str) -> dict[str, Any]:
    """
    Replay a saved workflow by passing its natural-language prompt to the
    configured browser agent (Ollama / Groq / Gemini).
    """
    wf = train_mod.get_workflow(wf_id)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")

    prompt = wf.get("prompt", "") or wf.get("replayPrompt", "")
    actions = wf.get("actions") or []
    if not prompt and not actions:
        raise HTTPException(status_code=422, detail="Workflow has no automation prompt. Re-record and save.")

    if not mcp_client.session:
        raise HTTPException(status_code=503, detail="Browser MCP is not connected. Restart the backend.")

    if actions:
        def on_progress(index: int, total: int, description: str) -> None:
            _run_progress[wf_id] = {
                "state": "running", "index": index, "total": total, "description": description,
            }

        try:
            result = await replay_structured_workflow(mcp_client, wf, on_progress=on_progress)
            _run_progress[wf_id] = {
                "state": "done", "index": len(actions), "total": len(actions), "description": "Completed",
            }
            return result
        except WorkflowReplayError as replay_error:
            failed_index = next(
                (i + 1 for i, a in enumerate(actions) if a is replay_error.failed_action), 0,
            )
            _run_progress[wf_id] = {
                "state": "failed", "index": failed_index,
                "total": len(actions), "description": str(replay_error),
            }
            if replay_error.is_checkpoint_failure:
                return {
                    "ok": False,
                    "answer": str(replay_error),
                    "provider_used": "deterministic",
                    "trace": replay_error.logs,
                    "summary": build_run_summary(wf.get("label", "Workflow"), actions),
                    "deterministic_failed": True,
                    "deterministic_error": str(replay_error),
                    "deterministic_trace": replay_error.logs,
                }
            fallback_prompt = build_replay_fallback_prompt(wf, replay_error)
            result = await _run_agent(
                fallback_prompt,
                max_iterations=settings.workflow_max_iterations,
            )
            result["deterministic_failed"] = True
            result["deterministic_error"] = str(replay_error)
            result["deterministic_trace"] = replay_error.logs
            result.setdefault("summary", build_run_summary(wf.get("label", "Workflow"), actions))
            return result

    result = await _run_agent(
        _wrap_workflow_prompt(wf),
        max_iterations=settings.workflow_max_iterations,
    )
    return result


@app.get("/api/train/workflows/{wf_id}/progress")
async def train_run_progress(wf_id: str) -> dict[str, Any]:
    """Live progress for a workflow run in flight (polled by the Train page)."""
    return _run_progress.get(wf_id, {"state": "idle"})


# ---------------------------------------------------------------------------
# Email — Gmail integration
# ---------------------------------------------------------------------------

@app.get("/api/email/status")
async def email_status() -> dict[str, Any]:
    return gmail_mod.get_status()


@app.post("/api/email/auth/start")
async def email_auth_start() -> dict[str, Any]:
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(status_code=503, detail="Google OAuth credentials not configured.")
    return {"auth_url": gmail_mod.get_auth_url()}


@app.get("/api/email/auth/callback")
async def email_auth_callback(code: str) -> HTMLResponse:
    import traceback
    try:
        await asyncio.to_thread(gmail_mod.exchange_code, code)
    except Exception as exc:
        tb = traceback.format_exc()
        print(f"[email/auth/callback ERROR]\n{tb}")
        return HTMLResponse(f"<pre style='color:red;padding:20px'>{tb}</pre>", status_code=500)
    return HTMLResponse("""<!doctype html><html><head><title>Connected</title>
<style>body{font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;background:#0a0a0a;color:#e5e5e5}
.box{text-align:center}.check{font-size:48px;margin-bottom:16px}.title{font-size:18px;font-weight:600;margin-bottom:8px}
.sub{font-size:13px;color:#888}</style></head>
<body><div class="box"><div class="check">✓</div>
<div class="title">Gmail Connected</div>
<div class="sub">You can close this tab and return to the app.</div></div>
<script>setTimeout(()=>window.close(),2000)</script></body></html>""")


class EmailDisconnectRequest(BaseModel):
    email: str


class EmailSwitchAccountRequest(BaseModel):
    email: str


@app.post("/api/email/auth/disconnect")
async def email_auth_disconnect(req: EmailDisconnectRequest) -> dict[str, Any]:
    await asyncio.to_thread(gmail_mod.disconnect, req.email)
    return {"disconnected": True}


@app.post("/api/email/account/switch")
async def email_account_switch(req: EmailSwitchAccountRequest) -> dict[str, Any]:
    await asyncio.to_thread(gmail_mod.set_active_account, req.email)
    return {"active_account": req.email}


@app.get("/api/email/messages")
async def email_list_messages(
    label: str = "INBOX",
    q: str = "",
    maxResults: int = 20,
    pageToken: str | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    if not gmail_mod.get_status()["connected"]:
        raise HTTPException(status_code=401, detail="Gmail not connected.")
    return await asyncio.to_thread(gmail_mod.list_messages, label, q, maxResults, pageToken, account)


@app.get("/api/email/labels")
async def email_list_labels(account: str | None = None) -> dict[str, Any]:
    if not gmail_mod.get_status()["connected"]:
        raise HTTPException(status_code=401, detail="Gmail not connected.")
    labels = await asyncio.to_thread(gmail_mod.list_labels, account)
    return {"labels": labels}


@app.get("/api/email/messages/{message_id}")
async def email_get_message(message_id: str, account: str | None = None) -> dict[str, Any]:
    if not gmail_mod.get_status()["connected"]:
        raise HTTPException(status_code=401, detail="Gmail not connected.")
    return await asyncio.to_thread(gmail_mod.get_message, message_id, account)


@app.post("/api/email/send")
async def email_send(req: EmailSendRequest) -> dict[str, Any]:
    if not gmail_mod.get_status()["connected"]:
        raise HTTPException(status_code=401, detail="Gmail not connected.")
    return await asyncio.to_thread(
        gmail_mod.send_message, req.to, req.subject, req.body, req.reply_to_message_id
    )


@app.post("/api/email/draft")
async def email_draft(req: EmailSendRequest) -> dict[str, Any]:
    if not gmail_mod.get_status()["connected"]:
        raise HTTPException(status_code=401, detail="Gmail not connected.")
    return await asyncio.to_thread(
        gmail_mod.create_draft, req.to, req.subject, req.body, req.reply_to_message_id
    )


@app.post("/api/email/ai/reply")
async def email_ai_reply(req: EmailAIReplyRequest) -> dict[str, Any]:
    if req.message_id:
        if not gmail_mod.get_status()["connected"]:
            raise HTTPException(status_code=401, detail="Gmail not connected.")
        msg = await asyncio.to_thread(gmail_mod.get_message, req.message_id)
        system = (
            f"You are an email assistant. Draft a reply to the email below in a {req.tone} tone. "
            "Return only the reply body — no subject line, no preamble like 'Here is a draft:'."
        )
        prompt = f"Original email:\n---\n{msg['body']}\n---\nInstructions: {req.prompt}"
    else:
        system = (
            f"You are an email assistant. Draft an email body in a {req.tone} tone. "
            "Return only the body text — no subject line, no preamble."
        )
        prompt = f"Instructions: {req.prompt}"
    reply = await _run_text_completion(prompt, system)
    return {"reply": reply}


@app.post("/api/email/ai/summarize")
async def email_ai_summarize(req: EmailAISummarizeRequest) -> dict[str, Any]:
    if not gmail_mod.get_status()["connected"]:
        raise HTTPException(status_code=401, detail="Gmail not connected.")
    msg = await asyncio.to_thread(gmail_mod.get_message, req.message_id)
    system = "Summarize this email in 2-3 sentences. Focus on action items and key information. Be concise."
    summary = await _run_text_completion(msg["body"], system)
    return {"summary": summary}


# ---------------------------------------------------------------------------
# Google Form auto-fill
# ---------------------------------------------------------------------------


def _find_snapshot_uid(snapshot: str, *search_texts: str) -> str | None:
    """Return the MCP a11y UID for the first element whose line contains any search text."""
    for line in snapshot.split("\n"):
        low = line.lower()
        if any(t.lower() in low for t in search_texts):
            m = re.search(r'\bref=([a-zA-Z0-9_-]+)\b|\buid[="\s:]+([a-zA-Z0-9_-]+)|\[([a-zA-Z0-9_-]+)\]|e[0-9a-f]{6,}', line)
            if m:
                return next(g for g in m.groups() if g) if m.groups() else m.group(0)
    return None


def _find_button_uid(snapshot: str, *search_texts: str) -> str | None:
    """Return the UID for a button/tab element whose label matches any search text.

    Unlike _find_snapshot_uid, this only matches lines where 'button' or 'tab'
    appears as the element role — prevents false positives from URLs or descriptions
    that happen to contain the search text.
    """
    uid_re = re.compile(r'uid=([a-zA-Z0-9_-]+)')
    for line in snapshot.split("\n"):
        low = line.lower()
        # Must be a button or tab element type
        if "button" not in low and " tab " not in low:
            continue
        if any(t.lower() in low for t in search_texts):
            m = uid_re.search(line)
            if m:
                return m.group(1)
    return None


def _find_file_upload_button_uid(snapshot: str, question_title: str | None = None) -> str | None:
    """Find the file upload button UID in the form snapshot.

    Google Forms renders file upload as a button whose description contains
    'supported file' (e.g. 'Upload 1 supported file. Max 10 MB. Required').
    We must match only button lines — not StaticText lines that mention 'upload'.
    """
    uid_re = re.compile(r'uid=([a-zA-Z0-9_-]+)')
    for line in snapshot.split("\n"):
        low = line.lower()
        if "button" not in low:
            continue
        # Primary signal: description mentions "supported file"
        if "supported file" in low:
            m = uid_re.search(line)
            if m:
                return m.group(1)
        # Secondary: button label / description explicitly says "add file"
        if "add file" in low:
            m = uid_re.search(line)
            if m:
                return m.group(1)
    # Tertiary: button whose text matches the question title and has upload-related description
    if question_title:
        qt_low = question_title.lower()
        for line in snapshot.split("\n"):
            low = line.lower()
            if "button" not in low:
                continue
            if qt_low in low and ("upload" in low or "file" in low):
                m = uid_re.search(line)
                if m:
                    return m.group(1)
    return None


async def _playwright_drive_upload(view_url: str, tmp_path: str, cdp_endpoint: str) -> bool:
    """Upload a file through Google Forms → Google Drive picker using Playwright.

    Google Forms file upload button opens the Drive picker either as a popup window
    or as a cross-origin iframe. Playwright can handle both cases and intercept the
    native file chooser that appears when clicking 'Upload from computer'.
    """
    try:
        from playwright.async_api import async_playwright, TimeoutError as PWTimeout
    except ImportError:
        log.error("[playwright_upload] playwright not installed")
        return False

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(cdp_endpoint)
        try:
            ctx = browser.contexts[0]

            # Find the form page we opened
            base_url = view_url.split("?")[0]
            form_page = None
            for pg in ctx.pages:
                if base_url in pg.url:
                    form_page = pg
            if not form_page:
                log.warning("[playwright_upload] form page not found; pages: %s", [pg.url for pg in ctx.pages])
                return False

            await form_page.bring_to_front()

            # Find the file upload button by its aria-description containing "supported file"
            upload_btn = form_page.locator('[aria-description*="supported file"]').first
            if not await upload_btn.count():
                # Fallback: any button whose description mentions upload
                upload_btn = form_page.locator('button[aria-label*="pload"]').first
            if not await upload_btn.count():
                log.warning("[playwright_upload] file upload button not found on page")
                return False

            log.info("[playwright_upload] found upload button, clicking to open Drive picker")

            # ── Try: Drive picker opens as a popup window ──────────────────────
            try:
                async with form_page.expect_popup(timeout=6000) as popup_info:
                    await upload_btn.click()
                popup = await popup_info.value
                await popup.wait_for_load_state("domcontentloaded", timeout=15000)
                log.info("[playwright_upload] Drive picker popup: %s", popup.url)

                uploaded = await _interact_with_drive_picker(popup, tmp_path, is_frame=False)
                if not uploaded:
                    await popup.close()
                    return False

                # Wait for Drive to finish uploading then close picker
                await asyncio.sleep(8)

                # Click OK / Select / Upload button to confirm selection back to form
                for label in ("Select", "Upload", "Open", "Ok", "Done"):
                    ok = popup.get_by_role("button", name=re.compile(label, re.I)).first
                    if await ok.count():
                        await ok.click()
                        await asyncio.sleep(2)
                        break

                try:
                    await popup.close()
                except Exception:
                    pass
                return True

            except PWTimeout:
                log.info("[playwright_upload] no popup detected; looking for iframe in page")

            # ── Try: Drive picker is a cross-origin iframe inside the form page ─
            await asyncio.sleep(3)
            drive_frame = None
            for frame in form_page.frames:
                if "drive.google.com" in frame.url or "picker" in frame.url.lower():
                    drive_frame = frame
                    log.info("[playwright_upload] found Drive iframe: %s", frame.url)
                    break

            if drive_frame:
                uploaded = await _interact_with_drive_picker(drive_frame, tmp_path, is_frame=True, parent_page=form_page)
                if uploaded:
                    await asyncio.sleep(8)
                    # Confirm selection (button is in the iframe or the parent page)
                    for label in ("Select", "Upload", "Open", "Ok", "Done"):
                        for target in (drive_frame, form_page):
                            ok = target.get_by_role("button", name=re.compile(label, re.I)).first
                            if await ok.count():
                                await ok.click()
                                await asyncio.sleep(2)
                                break
                    return True

            # ── Try: check if popup opened but was missed (list again) ──────────
            for pg in ctx.pages:
                if "drive.google.com" in pg.url or "picker" in pg.url.lower():
                    log.info("[playwright_upload] found Drive page: %s", pg.url)
                    uploaded = await _interact_with_drive_picker(pg, tmp_path, is_frame=False)
                    if uploaded:
                        await asyncio.sleep(8)
                        for label in ("Select", "Upload", "Open", "Ok", "Done"):
                            ok = pg.get_by_role("button", name=re.compile(label, re.I)).first
                            if await ok.count():
                                await ok.click()
                                await asyncio.sleep(2)
                                break
                        try:
                            await pg.close()
                        except Exception:
                            pass
                        return True

            log.warning("[playwright_upload] Drive picker not found as popup, iframe, or page")
            return False

        finally:
            pass  # don't close browser — we don't own it


async def _interact_with_drive_picker(target: Any, tmp_path: str, *, is_frame: bool, parent_page: Any = None) -> bool:
    """Click the Upload tab in the Drive picker and set the file via file chooser interception."""
    from playwright.async_api import TimeoutError as PWTimeout

    log.info("[playwright_upload] interacting with Drive picker (is_frame=%s)", is_frame)

    # The page/frame to listen for file chooser on
    chooser_page = parent_page if (is_frame and parent_page is not None) else target

    # Look for an "Upload" tab or "Upload from computer" button
    upload_selectors = [
        '[data-id="upload"]',
        '[aria-label*="pload from computer"]',
        '[aria-label*="pload from device"]',
        'div[role="tab"]:has-text("Upload")',
        'li[role="tab"]:has-text("Upload")',
        'span:has-text("Upload from computer")',
        'span:has-text("Upload from device")',
    ]

    upload_elem = None
    for sel in upload_selectors:
        el = target.locator(sel).first
        try:
            if await el.count():
                upload_elem = el
                log.info("[playwright_upload] found upload element via %r", sel)
                break
        except Exception:
            continue

    if not upload_elem:
        log.warning("[playwright_upload] no Upload tab found in picker")
        return False

    # Click Upload tab and intercept the file chooser it triggers
    try:
        async with chooser_page.expect_file_chooser(timeout=8000) as fc_info:
            await upload_elem.click()
        fc = await fc_info.value
        await fc.set_files(tmp_path)
        log.info("[playwright_upload] file chooser intercepted and file set: %s", tmp_path)
        return True
    except PWTimeout:
        log.warning("[playwright_upload] no file chooser appeared after clicking Upload tab")
        # Maybe we need to click a secondary 'Select files from device' button
        try:
            select_btn = target.locator(
                'button:has-text("Select files"), '
                '[aria-label*="Select files"], '
                'span:has-text("Select files from your device")'
            ).first
            if await select_btn.count():
                async with chooser_page.expect_file_chooser(timeout=8000) as fc_info:
                    await select_btn.click()
                fc = await fc_info.value
                await fc.set_files(tmp_path)
                log.info("[playwright_upload] file set via secondary Select button")
                return True
        except Exception as e2:
            log.warning("[playwright_upload] secondary Select button also failed: %s", e2)
        return False
    except Exception as e:
        log.warning("[playwright_upload] file chooser error: %s", e)
        return False


class FormParseRequest(BaseModel):
    url: str


class FormFileUpload(BaseModel):
    entry_id: str
    filename: str
    mime_type: str
    content_base64: str  # base64-encoded file content


class FormSubmitRequest(BaseModel):
    action_url: str
    responses: list[dict[str, Any]]
    files: list[FormFileUpload] = []


class FormAiFillRequest(BaseModel):
    questions: list[dict[str, Any]]


@app.post("/api/form/parse")
async def form_parse(req: FormParseRequest) -> dict[str, Any]:
    try:
        result = await asyncio.to_thread(form_mod.parse_form, req.url)
        return result
    except ValueError as exc:
        if "__sign_in_required__" not in str(exc):
            raise HTTPException(status_code=400, detail=str(exc))

    # Form requires sign-in — open a NEW MCP tab (existing tabs are untouched)
    if mcp_client.session is None:
        raise HTTPException(
            status_code=400,
            detail="Chrome not connected. Make sure Chrome is open.",
        )
    raw: str | None = None
    try:
        # Open new tab with the form URL
        await mcp_client.call_tool("new_page", {"url": req.url})
        await asyncio.sleep(3)  # let Google Forms JS fully execute

        # Explicitly select the form page by URL so evaluate_script targets it
        try:
            await mcp_client.call_tool("select_page", {"url": req.url})
        except Exception:
            pass  # best-effort; proceed anyway

        # Safe JS: wraps in try/catch so exceptions come back as JSON
        extract_result = await mcp_client.call_tool(
            "evaluate_script",
            {"function": (
                "() => { try {"
                "  return JSON.stringify({"
                "    data: window.FB_PUBLIC_LOAD_DATA_ || null,"
                "    action: (document.querySelector('form[action]') || {}).action || ''"
                "  });"
                "} catch(e) { return JSON.stringify({error: e.message}); } }"
            )},
        )
        log.info("[form/parse] evaluate_script result: %s", extract_result)
        if extract_result.get("is_error"):
            log.warning("[form/parse] MCP returned is_error=True")
        raw = next(
            (b["text"] for b in extract_result.get("content", []) if b.get("type") == "text"),
            None,
        )
        log.info("[form/parse] raw=%r", raw[:200] if raw else raw)
    finally:
        try:
            await mcp_client.call_tool("close_page", {})
        except Exception:
            pass

    if not raw:
        raise HTTPException(
            status_code=400,
            detail="No response from Chrome. Make sure you are signed in to Google in Chrome.",
        )

    # The MCP wraps JS return values in:
    #   Script ran on page and returned:\n```json\n"<json-string>"\n```
    # Extract the content from the markdown block, then unwrap double-encoding.
    try:
        m = re.search(r"```(?:json)?\n([\s\S]+?)\n```", raw)
        block = m.group(1).strip() if m else raw.strip()
        parsed = json.loads(block)
        # If JS did JSON.stringify the MCP further encodes it as a JSON string literal
        extracted = json.loads(parsed) if isinstance(parsed, str) else parsed
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Could not parse form data. Chrome returned: {raw[:300]}",
        )

    if extracted.get("error"):
        raise HTTPException(status_code=400, detail=f"JS error on form page: {extracted['error']}")

    fb_data = extracted.get("data")
    action_url = extracted.get("action", "") or ""
    if not fb_data:
        raise HTTPException(
            status_code=400,
            detail="Form data not found. The form may not have loaded or requires sign-in.",
        )

    return form_mod.parse_form_from_data(json.dumps(fb_data), action_url)


@app.post("/api/form/ai-fill")
async def form_ai_fill(req: FormAiFillRequest) -> dict[str, Any]:
    questions = req.questions
    kb_block = kb.to_prompt_block()

    q_lines: list[str] = []
    for i, q in enumerate(questions):
        line = f"{i}. [{q['type']}] {q['title']}"
        if q.get("options"):
            line += f"\n   Options: {', '.join(q['options'])}"
        if q.get("scale_min") is not None:
            line += f"\n   Scale: {q['scale_min']} to {q['scale_max']}"
            if q.get("scale_min_label"):
                line += f" ({q['scale_min_label']} → {q['scale_max_label']})"
        q_lines.append(line)

    system = (
        "You are a form-filling assistant. Using only the provided knowledge base, fill each question.\n"
        "Rules:\n"
        "- multiple_choice or dropdown: return exactly one string from the options list, or null\n"
        "- checkboxes: return a JSON array of selected option strings, or null\n"
        "- linear_scale: return a number (as a string) within range, or null\n"
        "- short_answer / paragraph: return a string, or null\n"
        "- date: return YYYY-MM-DD string, or null\n"
        "- time: return HH:MM string, or null\n"
        "- file_upload: always return null\n"
        "- Return null for ANYTHING you cannot answer confidently from the knowledge base\n"
        "Respond with ONLY a JSON array, one element per question in order."
    )
    prompt = (
        f"Knowledge base:\n{kb_block}\n\n"
        f"Questions:\n" + "\n".join(q_lines) +
        "\n\nReturn a JSON array of answers (same length as questions, nulls for unknowns)."
    )

    raw = await _run_text_completion(prompt, system)

    try:
        answers: list = json.loads(raw)
    except Exception:
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        try:
            answers = json.loads(m.group()) if m else []
        except Exception:
            answers = []

    if not isinstance(answers, list):
        answers = []
    while len(answers) < len(questions):
        answers.append(None)

    unknowns = [
        questions[i]["title"]
        for i, a in enumerate(answers)
        if (a is None or a == "") and questions[i].get("type") != "file_upload"
    ]
    if unknowns:
        send_windows_toast(
            "Form Fill — Input Needed",
            f"{len(unknowns)} field(s) need your input: "
            + ", ".join(unknowns[:3])
            + ("…" if len(unknowns) > 3 else ""),
        )

    unknown_indices = [
        i for i, a in enumerate(answers)
        if (a is None or a == "") and questions[i].get("type") != "file_upload"
    ]
    return {"answers": answers, "unknown_indices": unknown_indices}


@app.post("/api/form/submit")
async def form_submit(req: FormSubmitRequest) -> dict[str, Any]:
    status = await asyncio.to_thread(form_mod.submit_form, req.action_url, req.responses)
    if status in (200, 201, 302):
        return {"submitted": True}

    if status != 401:
        raise HTTPException(
            status_code=502,
            detail=f"Form submission failed (HTTP {status}). File uploads must be done manually.",
        )

    # 401 — form requires sign-in; submit via Chrome fetch() which carries session cookies
    if mcp_client.session is None:
        raise HTTPException(
            status_code=502,
            detail="Form requires sign-in to submit. Make sure Chrome is open.",
        )
    # DOM-based approach: fill the form like a human, let the browser handle cookies/CSRF
    view_url = re.sub(r"/formResponse$", "/viewform", req.action_url)
    temp_file_paths: list[str] = []
    try:
        await mcp_client.call_tool("new_page", {"url": view_url})
        await asyncio.sleep(3)  # wait for Google Forms SPA to fully render
        try:
            await mcp_client.call_tool("select_page", {"url": view_url})
        except Exception:
            pass

        def _parse_mcp_result(raw: str) -> Any:
            """Unwrap MCP markdown code-block + double-JSON-encoding."""
            mc = re.search(r'```(?:json)?\n([\s\S]+?)\n```', raw)
            block = mc.group(1).strip() if mc else raw.strip()
            obj = json.loads(block)
            return json.loads(obj) if isinstance(obj, str) else obj

        # Step 1: Fill each answer via DOM
        # evaluate_script requires an arrow function: () => { ... }
        answers_js = json.dumps(req.responses)
        fill_js = (
            "() => {"
            f"  var answers = {answers_js};"
            "  var filled = 0, skipped = [];"
            "  for (var i = 0; i < answers.length; i++) {"
            "    var ans = answers[i];"
            "    if (!ans.entry_id || !ans.value || ans.type === 'file_upload') { skipped.push(ans.entry_id); continue; }"
            "    var vals = Array.isArray(ans.value) ? ans.value : [String(ans.value)];"
            "    if (ans.type === 'multiple_choice' || ans.type === 'dropdown' || ans.type === 'checkboxes') {"
            "      for (var j = 0; j < vals.length; j++) {"
            "        var v = vals[j];"
            "        var el = document.querySelector('[data-value=\"' + v + '\"]');"
            "        if (!el) {"
            "          var all = document.querySelectorAll('[role=\"radio\"],[role=\"checkbox\"],[role=\"option\"]');"
            "          for (var k = 0; k < all.length; k++) { if (all[k].textContent.trim() === v) { el = all[k]; break; } }"
            "        }"
            "        if (el) { el.click(); filled++; }"
            "      }"
            "    } else {"
            "      var nm = 'entry.' + ans.entry_id;"
            "      var inp = document.querySelector('input[name=\"' + nm + '\"]') || document.querySelector('textarea[name=\"' + nm + '\"]');"
            "      if (inp) { inp.focus(); inp.value = vals[0]; inp.dispatchEvent(new Event('input',{bubbles:true})); inp.dispatchEvent(new Event('change',{bubbles:true})); filled++; }"
            "    }"
            "  }"
            "  return JSON.stringify({filled: filled, skipped: skipped});"
            "}"
        )
        fill_result = await mcp_client.call_tool("evaluate_script", {"function": fill_js})
        raw_fill = next((b["text"] for b in fill_result.get("content", []) if b.get("type") == "text"), "")
        log.info("[form/submit] fill result: %r", raw_fill[:200])

        # Step 1b: Upload files via MCP (snapshot-after-click) with Playwright fallback
        if req.files:
            try:
                # Write all files to temp disk first
                for file_req in req.files:
                    suffix = os.path.splitext(file_req.filename)[1] if "." in file_req.filename else ".bin"
                    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
                    try:
                        os.write(fd, base64.b64decode(file_req.content_base64))
                    finally:
                        os.close(fd)
                    temp_file_paths.append(tmp_path)

                for idx, file_req in enumerate(req.files):
                    tmp_path = temp_file_paths[idx]

                    # ── 1. Find the file upload button in current snapshot ─────────
                    snap_r = await mcp_client.call_tool("take_snapshot", {})
                    snap_txt = next((b["text"] for b in snap_r.get("content", []) if b.get("type") == "text"), "")
                    add_uid = _find_file_upload_button_uid(snap_txt)
                    log.info("[form/submit] file upload button uid=%r", add_uid)

                    if not add_uid:
                        log.warning("[form/submit] file upload button not found in snapshot")
                        continue

                    # ── 2. Click the button — Drive picker will open (popup or iframe) ──
                    await mcp_client.call_tool("click", {"uid": add_uid})
                    log.info("[form/submit] clicked file upload button, waiting for Drive picker...")
                    await asyncio.sleep(3)

                    # ── 3. Snapshot AFTER click — see what the picker looks like ──────
                    post_snap_r = await mcp_client.call_tool("take_snapshot", {})
                    post_snap = next((b["text"] for b in post_snap_r.get("content", []) if b.get("type") == "text"), "")
                    log.info("[form/submit] post-click snapshot:\n%s", post_snap)

                    # ── 4. Look for Browse/Upload button inside the picker ──────────
                    # Use button-only search so URL fragments like "upload_background"
                    # don't produce false positives on RootWebArea lines.
                    upload_uid = _find_button_uid(
                        post_snap,
                        "Browse",
                        "Upload from computer", "Upload from device",
                        "Upload from Computer", "Upload from Device",
                        "Select files from your device",
                        "Choose files",
                    )
                    # Fallback: generic search only if button search failed
                    if not upload_uid:
                        upload_uid = _find_snapshot_uid(post_snap, "Browse")
                    log.info("[form/submit] picker upload element uid=%r", upload_uid)

                    if upload_uid and upload_uid != add_uid:
                        # Drive picker is visible in a11y tree — upload_file will intercept
                        # the native file chooser that clicking the Upload tab triggers
                        up_r = await mcp_client.call_tool(
                            "upload_file", {"uid": upload_uid, "filePath": tmp_path}
                        )
                        raw_up = next((b["text"] for b in up_r.get("content", []) if b.get("type") == "text"), "")
                        log.info("[form/submit] MCP upload_file result: %r", raw_up)
                        await asyncio.sleep(6)

                        # After upload, look for Select/OK button to confirm
                        confirm_snap_r = await mcp_client.call_tool("take_snapshot", {})
                        confirm_snap = next((b["text"] for b in confirm_snap_r.get("content", []) if b.get("type") == "text"), "")
                        log.info("[form/submit] post-upload snapshot:\n%s", confirm_snap)
                        for label in ("Select", "Upload", "Open", "Ok", "Done", "Insert"):
                            confirm_uid = _find_button_uid(confirm_snap, label)
                            if confirm_uid and confirm_uid != upload_uid:
                                await mcp_client.call_tool("click", {"uid": confirm_uid})
                                log.info("[form/submit] clicked confirm button uid=%r label=%r", confirm_uid, label)
                                await asyncio.sleep(2)
                                break
                    else:
                        # Drive picker NOT in snapshot — try Playwright (popup/iframe)
                        log.info("[form/submit] picker not in snapshot, trying Playwright")
                        cdp_endpoint = await form_mod._find_chrome_cdp_endpoint()
                        log.info("[form/submit] CDP endpoint: %r", cdp_endpoint)
                        if cdp_endpoint:
                            uploaded = await _playwright_drive_upload(view_url, tmp_path, cdp_endpoint)
                            log.info("[form/submit] Playwright upload: %s", uploaded)
                        else:
                            log.warning("[form/submit] No CDP endpoint found — file upload skipped")

            except Exception as up_exc:
                log.warning("[form/submit] file upload error: %s", up_exc, exc_info=True)

        await asyncio.sleep(0.5)

        # Step 2: Click the Submit button
        click_js = (
            "() => {"
            "  var btn = document.querySelector('[jsname=\"OCpkoe\"]');"
            "  if (!btn) {"
            "    var btns = document.querySelectorAll('[role=\"button\"]');"
            "    for (var i = 0; i < btns.length; i++) {"
            "      var t = btns[i].textContent.trim();"
            "      if (t === 'Submit' || t === 'Next') { btn = btns[i]; break; }"
            "    }"
            "  }"
            "  if (!btn) return JSON.stringify({clicked: false, reason: 'no_button'});"
            "  btn.click();"
            "  return JSON.stringify({clicked: true, label: btn.textContent.trim()});"
            "}"
        )
        click_result = await mcp_client.call_tool("evaluate_script", {"function": click_js})
        raw_click = next((b["text"] for b in click_result.get("content", []) if b.get("type") == "text"), "")
        log.info("[form/submit] click result: %r", raw_click[:200])

        # Step 3: Wait for SPA to render confirmation (Google Forms stays on same URL)
        await asyncio.sleep(3)

        check_js = (
            "() => {"
            "  var url = window.location.href;"
            "  var txt = document.body ? document.body.innerText : '';"
            "  var low = txt.toLowerCase();"
            "  var ok = url.indexOf('formResponse') !== -1"
            "    || low.indexOf('your response has been recorded') !== -1"
            "    || low.indexOf('thank you') !== -1"
            "    || low.indexOf('response was recorded') !== -1;"
            # Detect client-side validation errors (required fields not filled)
            "  var hasRequired = low.indexOf('this is a required question') !== -1"
            "    || low.indexOf('please fill in this field') !== -1;"
            # Find which required file upload fields are blocking
            "  var fileLabels = [];"
            "  var groups = document.querySelectorAll('[role=\"listitem\"]');"
            "  for (var g = 0; g < groups.length; g++) {"
            "    var grp = groups[g];"
            "    if (grp.querySelector('input[type=\"file\"]') || grp.textContent.indexOf('Add File') !== -1) {"
            "      if (grp.querySelector('[aria-invalid=\"true\"]') || grp.textContent.toLowerCase().indexOf('required') !== -1) {"
            "        var heading = grp.querySelector('[role=\"heading\"]');"
            "        fileLabels.push(heading ? heading.textContent.trim() : 'file upload field');"
            "      }"
            "    }"
            "  }"
            "  return JSON.stringify({ok: ok, hasRequired: hasRequired, fileLabels: fileLabels, url: url, snippet: txt.substring(0, 300)});"
            "}"
        )
        check_result = await mcp_client.call_tool("evaluate_script", {"function": check_js})
        raw_check = next((b["text"] for b in check_result.get("content", []) if b.get("type") == "text"), "")
        log.info("[form/submit] success check: %r", raw_check[:500])

        try:
            obj = _parse_mcp_result(raw_check)
            if isinstance(obj, dict):
                if obj.get("ok"):
                    return {"submitted": True}
                if obj.get("hasRequired") or obj.get("fileLabels"):
                    labels = obj.get("fileLabels") or ["file upload field"]
                    if req.files:
                        # Files were sent but upload may have failed or took too long
                        raise HTTPException(
                            status_code=502,
                            detail=(
                                f"File was sent but Google Forms did not register it for field(s): {', '.join(labels)}. "
                                "Try selecting the file again — the upload may have timed out."
                            ),
                        )
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            f"Form has required file upload field(s): {', '.join(labels)}. "
                            "Please choose a file using the file picker in the form."
                        ),
                    )
                log.warning("[form/submit] not confirmed: url=%r snippet=%r", obj.get("url", ""), obj.get("snippet", "")[:200])
        except HTTPException:
            raise
        except Exception as parse_exc:
            log.warning("[form/submit] check parse error: %s raw=%r", parse_exc, raw_check[:200])

        raise HTTPException(
            status_code=502,
            detail="Form submitted but confirmation could not be verified.",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Chrome form submit failed: {exc}")
    finally:
        for tp in temp_file_paths:
            try:
                os.unlink(tp)
            except Exception:
                pass
        try:
            await mcp_client.call_tool("close_page", {})
        except Exception:
            pass
