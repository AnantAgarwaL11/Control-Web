"""Ollama-driven agent loop using Ollama's OpenAI-compatible REST API.

Supports:
  - Tool use (function calling) for browser automation — requires a model that supports it
    e.g. llama3.2, qwen2.5, mistral-nemo, command-r
  - Vision for screenshot analysis — requires a vision model e.g. llava, llava-llama3, moondream
  - Zero API keys — runs fully locally via Ollama

Set in .env:
  AI_PROVIDER=ollama
  OLLAMA_BASE_URL=http://localhost:11434
  OLLAMA_MODEL=llama3.2
  OLLAMA_VISION_MODEL=llava
"""

from __future__ import annotations

import json
import asyncio
from typing import Any

import httpx

from app.mcp_client import MCPBrowserClient
from app.tool_utils import coerce_tool_args

DEFAULT_SYSTEM_PROMPT = """You are an expert browser-automation agent with access to a real Chrome browser via chrome-devtools-mcp.

WORKFLOW:
1. If the user says "current page", "this page", "this form", or "already open":
   - Call list_pages to see all open tabs.
   - Select the tab that is NOT localhost (not 127.0.0.1, not localhost:3000).
   - Use select_page to switch to it, then take_snapshot. Do NOT navigate away.
2. For ALL other tasks: ALWAYS open a NEW tab using new_page with the target URL.
   - Never use navigate_page on an existing tab — always use new_page first.
   - This keeps the user's existing tabs untouched.
3. Use take_snapshot to understand page structure and get element UIDs for interaction.
4. After each significant action take a new snapshot to see the updated state.
5. Use take_screenshot only when the user explicitly asks for a visual.
6. Handle cookie banners and popups by clicking their close/accept buttons first.
7. When done, reply with a clear plain-text answer. No more tool calls after the final answer.

FORM FILLING WITH KNOWLEDGE BASE:
- When asked to fill a form, FIRST call get_knowledge_base.
- Map KB fields to form fields intelligently.
- For any missing required field, call request_user_input (NOT ask_user_in_browser).
  List ALL missing fields in ONE call so the user only sees one popup.
- After user answers, save each answer with save_to_knowledge_base.

CAPTCHA HANDLING:
- If a CAPTCHA (reCAPTCHA, hCaptcha, image puzzle, etc.) appears, call request_captcha_solve immediately.
- Do NOT try to solve the CAPTCHA yourself.

IMPORTANT:
- ALWAYS use new_page instead of navigate_page for fresh navigation.
- Prefer take_snapshot over take_screenshot (faster, more accurate).
- Never guess UIDs — always get them from the latest snapshot.
- When user asks to schedule something, ALWAYS call create_schedule immediately."""


_VIRTUAL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_schedule",
            "description": "Create a scheduled task to run this browser automation at a specific time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "prompt": {"type": "string"},
                    "schedule_type": {"type": "string", "enum": ["once", "daily", "cron"]},
                    "run_at": {"type": "string"},
                    "cron_expr": {"type": "string"},
                    "timezone": {"type": "string"},
                },
                "required": ["label", "prompt", "schedule_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_knowledge_base",
            "description": "Retrieve the user's personal/professional knowledge base. Call this FIRST before filling any form.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_to_knowledge_base",
            "description": "Save a new piece of information to the user's knowledge base for future use.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["key", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_user_input",
            "description": "Use this when you need information from the user not in the knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {
                    "fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field_name": {"type": "string"},
                                "question": {"type": "string"},
                                "kb_key": {"type": "string"},
                            },
                            "required": ["field_name", "question", "kb_key"],
                        },
                    },
                    "partial_message": {"type": "string"},
                },
                "required": ["fields"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_captcha_solve",
            "description": "Call this immediately when a CAPTCHA appears on the page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "captcha_type": {"type": "string"},
                    "instruction": {"type": "string"},
                },
                "required": ["instruction"],
            },
        },
    },
]


_ALLOWED_SCHEMA_KEYS = {
    "type", "properties", "required", "items", "enum", "description",
    "nullable", "format", "title", "minimum", "maximum",
    "minItems", "maxItems", "minLength", "maxLength", "pattern",
}


def _clean_schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    cleaned: dict[str, Any] = {}
    for k, v in schema.items():
        if k not in _ALLOWED_SCHEMA_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            cleaned[k] = {pk: _clean_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            cleaned[k] = _clean_schema(v) if isinstance(v, dict) else v
        elif k == "type" and isinstance(v, list):
            non_null = [t for t in v if t != "null"]
            cleaned[k] = non_null[0] if non_null else "string"
        else:
            cleaned[k] = v
    if cleaned.get("type") == "object" and "properties" not in cleaned:
        cleaned["properties"] = {}
    return cleaned


def _mcp_tool_to_ollama(tool: dict[str, Any]) -> dict[str, Any]:
    schema = _clean_schema(tool.get("input_schema", {}) or {})
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": schema,
        },
    }


def _extract_screenshots(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"data": b["data"], "mime_type": b.get("mimeType", b.get("mime_type", "image/png"))}
        for b in blocks
        if b.get("type") == "image" and b.get("data")
    ]


def _summarize_blocks(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for b in blocks:
        if b["type"] == "text":
            parts.append(b["text"])
        elif b["type"] == "image":
            parts.append("[screenshot captured]")
        elif b["type"] == "resource" and b.get("text"):
            parts.append(b["text"])
        else:
            parts.append(f"<{b['type']}>")
    return "\n".join(parts) if parts else "(no output)"


class OllamaAgent:
    """Browser automation agent powered by a local Ollama model."""

    def __init__(
        self,
        mcp: MCPBrowserClient,
        base_url: str,
        model: str,
        max_iterations: int = 30,
    ) -> None:
        self.mcp = mcp
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.max_iterations = max_iterations

    async def _call_ollama(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
            "stream": False,
        }
        # Only pass tools if the model likely supports them
        if tools:
            payload["tools"] = tools

        async with httpx.AsyncClient(timeout=45) as client:
            resp = await client.post(
                f"{self.base_url}/v1/chat/completions",
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            if resp.is_error:
                try:
                    detail = resp.json()
                except Exception:
                    detail = resp.text
                raise RuntimeError(f"Ollama API {resp.status_code}: {detail}")
            return resp.json()

    async def run(
        self,
        prompt: str,
        system_prompt: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        mcp_tools = await self.mcp.list_tools()
        tools = [_mcp_tool_to_ollama(t) for t in mcp_tools] + _VIRTUAL_TOOLS
        tool_schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
        sys_prompt = system_prompt or DEFAULT_SYSTEM_PROMPT

        messages: list[dict[str, Any]] = []
        for m in (history or []):
            role = "user" if m["role"] == "user" else "assistant"
            messages.append({"role": role, "content": m.get("content") or ""})
        messages.append({"role": "user", "content": prompt})

        trace: list[dict[str, Any]] = []
        screenshots: list[dict[str, Any]] = []
        scheduled_task_result: dict[str, Any] | None = None
        needs_input: list[dict[str, Any]] | None = None
        total_input_tokens = 0
        total_output_tokens = 0

        for i in range(self.max_iterations):
            data = await self._call_ollama(messages, tools, sys_prompt)

            usage = data.get("usage", {})
            total_input_tokens += usage.get("prompt_tokens", 0)
            total_output_tokens += usage.get("completion_tokens", 0)

            choice = data["choices"][0]
            message = choice["message"]
            finish_reason = choice.get("finish_reason", "")

            messages.append(message)

            tool_calls = message.get("tool_calls") or []
            text_content = message.get("content") or ""

            if text_content:
                trace.append({"step": i, "kind": "assistant_text", "text": text_content})

            if not tool_calls:
                return {
                    "answer": text_content.strip(),
                    "iterations": i + 1,
                    "stop_reason": finish_reason,
                    "trace": trace,
                    "screenshots": screenshots,
                    "scheduled_task": scheduled_task_result,
                    "needs_input": needs_input,
                    "tokens": {
                        "input": total_input_tokens,
                        "output": total_output_tokens,
                        "total": total_input_tokens + total_output_tokens,
                    },
                }

            for tc in tool_calls:
                tc_id = tc.get("id", f"call_{i}")
                fn = tc["function"]
                name = fn["name"]
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                args = coerce_tool_args(args, tool_schemas.get(name, {}))

                trace.append({"step": i, "kind": "tool_use", "name": name, "input": args})

                try:
                    if name == "create_schedule":
                        from app import scheduler as sched
                        task = sched.create_task(
                            prompt=args.get("prompt", ""),
                            schedule_type=args.get("schedule_type", "daily"),
                            run_at=args.get("run_at"),
                            cron_expr=args.get("cron_expr"),
                            timezone=args.get("timezone", "Asia/Kolkata"),
                            label=args.get("label", ""),
                        )
                        scheduled_task_result = task
                        tool_output = f"Scheduled task created: {task.get('label')} — {task.get('schedule_type')}"
                        trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": False, "summary": tool_output})

                    elif name == "request_user_input":
                        fields = args.get("fields", [])
                        needs_input = fields
                        tool_output = f"Requesting user input for {len(fields)} field(s)"
                        trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": False, "summary": tool_output})

                    elif name == "get_knowledge_base":
                        from app import knowledge as kb
                        tool_output = kb.to_prompt_block()
                        trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": False, "summary": f"{len(kb.get_flat())} entries loaded"})

                    elif name == "save_to_knowledge_base":
                        from app import knowledge as kb
                        key = args.get("key", "")
                        value = args.get("value", "")
                        kb.upsert(key, value)
                        tool_output = f"Saved: {key} = {value}"
                        trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": False, "summary": tool_output})

                    elif name == "request_captcha_solve":
                        instruction = args.get("instruction", "Please solve the CAPTCHA in Chrome and click Submit.")
                        captcha_type = args.get("captcha_type", "CAPTCHA")
                        captcha_info = {"instruction": instruction, "captcha_type": captcha_type}
                        from app.notify import send_windows_toast
                        send_windows_toast(
                            title=f"🔒 {captcha_type} detected — solve it in Chrome",
                            message=f"{instruction}\nThen click 'CAPTCHA Solved' in Web Control to continue.",
                        )
                        tool_output = f"User notified to solve {captcha_type}."
                        trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": False, "summary": tool_output})
                        messages.append({"role": "tool", "tool_call_id": tc_id, "content": tool_output})
                        return {
                            "answer": f"A {captcha_type} was detected. Please solve it in Chrome, then click the **'CAPTCHA Solved'** button to continue.",
                            "iterations": i + 1,
                            "stop_reason": "captcha",
                            "trace": trace,
                            "screenshots": screenshots,
                            "scheduled_task": scheduled_task_result,
                            "needs_input": needs_input,
                            "captcha": captcha_info,
                            "tokens": {
                                "input": total_input_tokens,
                                "output": total_output_tokens,
                                "total": total_input_tokens + total_output_tokens,
                            },
                        }

                    else:
                        result = await self.mcp.call_tool(name, args)
                        imgs = _extract_screenshots(result["content"])
                        if imgs:
                            for img in imgs:
                                screenshots.append({"step": i, "tool": name, **img})
                        tool_output = _summarize_blocks(result["content"])
                        trace.append({
                            "step": i,
                            "kind": "tool_result",
                            "name": name,
                            "is_error": result["is_error"],
                            "summary": tool_output[:500],
                        })

                except Exception as e:
                    tool_output = f"Error: {e!s}"
                    trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": True, "summary": tool_output})

                messages.append({"role": "tool", "tool_call_id": tc_id, "content": tool_output})

            if needs_input is not None:
                return {
                    "answer": "I need some information to continue. Please answer the questions below.",
                    "iterations": i + 1,
                    "stop_reason": "needs_input",
                    "trace": trace,
                    "screenshots": screenshots,
                    "scheduled_task": scheduled_task_result,
                    "needs_input": needs_input,
                    "tokens": {
                        "input": total_input_tokens,
                        "output": total_output_tokens,
                        "total": total_input_tokens + total_output_tokens,
                    },
                }

        return {
            "answer": "Reached maximum iterations. The task may be too complex — try increasing max iterations or breaking it into smaller steps.",
            "iterations": self.max_iterations,
            "stop_reason": "max_iterations",
            "trace": trace,
            "screenshots": screenshots,
            "scheduled_task": scheduled_task_result,
            "tokens": {
                "input": total_input_tokens,
                "output": total_output_tokens,
                "total": total_input_tokens + total_output_tokens,
            },
        }


# ── Vision: Screenshot → Prompt Generation ───────────────────────────────────

MAX_VISION_STEPS = 10          # cap images sent to VPS Ollama per recording
VISION_CONCURRENCY = 2         # parallel vision calls


def _normalize_b64(screenshot: str) -> str:
    """Strip data-URL prefix if the extension sent a full data URL."""
    if not screenshot:
        return ""
    if screenshot.startswith("data:"):
        return screenshot.split(",", 1)[-1]
    return screenshot


def _step_text(step: dict, index: int) -> str:
    evt = step.get("event", {})
    evt_type = evt.get("type", "unknown")
    parts = [f"Step {index + 1}: {evt_type.upper()}"]
    if evt.get("url"):
        parts.append(f"  URL: {evt['url']}")
    if evt.get("label"):
        parts.append(f"  Element: '{evt['label']}'")
    if evt.get("value"):
        parts.append(f"  Value typed: \"{evt['value']}\"")
    return "\n".join(parts)


def _select_vision_indices(step_count: int) -> list[int]:
    """Pick up to MAX_VISION_STEPS indices (always first + last)."""
    if step_count <= MAX_VISION_STEPS:
        return list(range(step_count))
    indices = {0, step_count - 1}
    slots = MAX_VISION_STEPS - 2
    for i in range(slots):
        indices.add(int((i + 1) * (step_count - 1) / (slots + 1)))
    return sorted(indices)


async def _describe_step_vision(
    client: httpx.AsyncClient,
    base_url: str,
    vision_model: str,
    step: dict,
    index: int,
    total: int,
) -> str:
    """Use Ollama native /api/chat with a single screenshot."""
    text = _step_text(step, index)
    b64 = _normalize_b64(step.get("screenshot") or "")
    if not b64:
        return f"{text}\n  (no screenshot)"

    payload: dict[str, Any] = {
        "model": vision_model,
        "messages": [{
            "role": "user",
            "content": (
                f"{text}\n\n"
                "Describe what's visible on screen that's relevant to this action "
                "(page title, buttons, form fields, URL bar). Keep it to 1-3 sentences."
            ),
            "images": [b64],
        }],
        "stream": False,
    }

    resp = await client.post(f"{base_url.rstrip('/')}/api/chat", json=payload)
    if resp.is_error:
        raise RuntimeError(f"Vision step {index + 1} failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    visual = (data.get("message") or {}).get("content", "").strip()
    return f"{text}\n  Visual: {visual}" if visual else text


async def _synthesize_prompt(
    client: httpx.AsyncClient,
    base_url: str,
    chat_model: str,
    label: str,
    goal: str,
    step_descriptions: list[str],
    start_url: str = "",
) -> str:
    """Turn step descriptions into a final automation prompt via text model."""
    numbered = "\n\n".join(step_descriptions)
    system_msg = (
        "You are a browser automation expert. Given cleaned recorded user actions "
        "(with optional visual descriptions), write a clear automation prompt.\n\n"
        "Rules:\n"
        "- Use the provided START URL exactly — never localhost or Web Control URLs\n"
        "- ONE fill step per form field with the FINAL value only (no incremental typing)\n"
        "- Include scroll/navigation if implied between pages or sections (e.g. contact form)\n"
        "- If a CAPTCHA (reCAPTCHA) was visible, add: solve CAPTCHA via request_captcha_solve\n"
        "- Reference elements by visible labels/placeholder text, NOT CSS selectors\n"
        "- Number every step; end with submit/confirm action\n\n"
        "Output format:\n"
        "WORKFLOW: <name>\n"
        "GOAL: <what this achieves>\n"
        "START URL: <url>\n\n"
        "STEPS:\n"
        "1. ...\n"
        "2. ...\n"
    )
    start_line = start_url or "(infer from steps — must not be localhost)"
    user_msg = (
        f"Workflow name: {label or 'Untitled'}\n"
        f"Goal: {goal or 'Automate the recorded task'}\n"
        f"START URL (required): {start_line}\n\n"
        f"Cleaned recorded actions:\n\n{numbered}\n\n"
        "Write the automation prompt now."
    )

    resp = await client.post(
        f"{base_url.rstrip('/')}/api/chat",
        json={
            "model": chat_model,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ],
            "stream": False,
        },
    )
    if resp.is_error:
        raise RuntimeError(f"Prompt synthesis failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    content = (data.get("message") or {}).get("content", "").strip()
    if not content:
        raise RuntimeError("Ollama returned an empty prompt")
    return content


async def generate_workflow_prompt_ollama(
    steps: list[dict],
    label: str,
    goal: str,
    base_url: str,
    vision_model: str,
    chat_model: str | None = None,
    start_url: str = "",
) -> str:
    """Analyse recorded steps via Ollama vision (VPS-safe batched calls) and synthesise a prompt."""
    if not steps:
        raise ValueError("No steps provided")

    base_url = base_url.rstrip("/")
    chat_model = chat_model or vision_model
    total = len(steps)
    vision_indices = set(_select_vision_indices(total))

    async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=30.0)) as client:
        sem = asyncio.Semaphore(VISION_CONCURRENCY)

        async def describe(idx: int) -> tuple[int, str]:
            if idx not in vision_indices:
                return idx, _step_text(steps[idx], idx)
            async with sem:
                desc = await _describe_step_vision(
                    client, base_url, vision_model, steps[idx], idx, total
                )
                return idx, desc

        results = await asyncio.gather(*[describe(i) for i in range(total)])
        step_descriptions = [desc for _, desc in sorted(results, key=lambda x: x[0])]

        return await _synthesize_prompt(
            client, base_url, chat_model, label, goal, step_descriptions, start_url
        )
