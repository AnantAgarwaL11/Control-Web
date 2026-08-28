"""Groq-driven agent loop using the OpenAI-compatible Groq API."""

from __future__ import annotations

import json
import asyncio
from typing import Any

import httpx

from app.mcp_client import MCPBrowserClient
from app.tool_utils import coerce_tool_args

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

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
- After calling request_captcha_solve, use wait_for with a long timeout (60000ms) to wait for the page to change.

IMPORTANT:
- ALWAYS use new_page instead of navigate_page for fresh navigation.
- Prefer take_snapshot over take_screenshot (faster, more accurate).
- Never guess UIDs — always get them from the latest snapshot.
- Tool call arguments must match their declared type exactly: booleans must be JSON true/false (NEVER strings like "true"), and numbers/integers (e.g. timeout) must be JSON numbers (NEVER quoted strings like "30000").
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
            "description": "Use this when you need information from the user not in the knowledge base. List ALL missing fields at once.",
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
    {
        "type": "function",
        "function": {
            "name": "ask_user_in_browser",
            "description": "Show a native popup dialog on the CURRENT tab asking the user for information.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field_name": {"type": "string"},
                    "question": {"type": "string"},
                },
                "required": ["field_name", "question"],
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
            # Groq doesn't support array types like ["string", "null"] — pick first non-null
            non_null = [t for t in v if t != "null"]
            cleaned[k] = non_null[0] if non_null else "string"
        else:
            cleaned[k] = v
    if cleaned.get("type") == "object" and "properties" not in cleaned:
        cleaned["properties"] = {}
    return cleaned


def _mcp_tool_to_groq(tool: dict[str, Any]) -> dict[str, Any]:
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
            parts.append(f"[screenshot captured]")
        elif b["type"] == "resource" and b.get("text"):
            parts.append(b["text"])
        else:
            parts.append(f"<{b['type']}>")
    return "\n".join(parts) if parts else "(no output)"


class GroqAgent:
    def __init__(
        self,
        mcp: MCPBrowserClient,
        api_key: str,
        model: str,
        max_iterations: int = 30,
    ) -> None:
        self.mcp = mcp
        self.api_key = api_key
        self.model = model
        self.max_iterations = max_iterations

    async def _call_groq(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
            "tools": tools,
            "tool_choice": "auto",
        }
        async with httpx.AsyncClient(timeout=120) as client:
            for attempt in range(4):
                resp = await client.post(
                    GROQ_API_URL,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                )
                if resp.status_code == 429:
                    retry_after = resp.headers.get("retry-after")
                    wait = int(retry_after) if retry_after and retry_after.isdigit() else min(2 ** attempt * 3, 30)
                    if attempt < 3:
                        await asyncio.sleep(wait)
                        continue
                if resp.is_error:
                    try:
                        detail = resp.json()
                    except Exception:
                        detail = resp.text
                    raise RuntimeError(f"Groq API {resp.status_code}: {detail}")
                return resp.json()
            raise RuntimeError("Groq API 429: rate limit exceeded after retries")

    async def run(
        self,
        prompt: str,
        system_prompt: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        mcp_tools = await self.mcp.list_tools()
        tools = [_mcp_tool_to_groq(t) for t in mcp_tools] + _VIRTUAL_TOOLS
        tool_schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
        sys_prompt = system_prompt or DEFAULT_SYSTEM_PROMPT

        # Build message history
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
            data = None
            for tool_retry in range(3):
                try:
                    data = await self._call_groq(messages, tools, sys_prompt)
                    break
                except RuntimeError as e:
                    err = str(e)
                    err_lower = err.lower()
                    if tool_retry < 2 and ("tool call validation" in err_lower or "tool_use_failed" in err_lower):
                        messages.append({
                            "role": "user",
                            "content": (
                                f"Tool call rejected by schema validation: {err}\n"
                                "Fix the argument types and retry: boolean fields must be JSON true/false "
                                "(not strings like \"true\"), and number/integer fields (e.g. timeout) must "
                                "be JSON numbers (not quoted strings like \"30000\")."
                            ),
                        })
                        continue
                    raise
            assert data is not None

            usage = data.get("usage", {})
            total_input_tokens += usage.get("prompt_tokens", 0)
            total_output_tokens += usage.get("completion_tokens", 0)

            choice = data["choices"][0]
            message = choice["message"]
            finish_reason = choice.get("finish_reason", "")

            # Add assistant message to history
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
                    "tokens": {"input": total_input_tokens, "output": total_output_tokens, "total": total_input_tokens + total_output_tokens},
                }

            # Process tool calls
            for tc in tool_calls:
                tc_id = tc["id"]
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

                    elif name == "ask_user_in_browser":
                        field_name = args.get("field_name", "field")
                        question = args.get("question", f"What should I enter for '{field_name}'?")
                        js = f"() => window.prompt('Web Control needs your input for \"{field_name}\":\\n\\n{question}')"
                        result = await self.mcp.call_tool("evaluate_script", {"function": js})
                        answer_blocks = _summarize_blocks(result["content"])
                        user_answer = answer_blocks.strip() if answer_blocks and answer_blocks != "(no output)" else ""
                        if user_answer and user_answer.lower() not in ("null", "none", "undefined"):
                            tool_output = f"User answered '{field_name}': {user_answer}"
                        else:
                            tool_output = f"User cancelled or left '{field_name}' blank"
                            user_answer = ""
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
                            "answer": f"A {captcha_type} was detected. Please solve it in Chrome, then click the **'CAPTCHA Solved'** button that appeared in Web Control to continue.",
                            "iterations": i + 1,
                            "stop_reason": "captcha",
                            "trace": trace,
                            "screenshots": screenshots,
                            "scheduled_task": scheduled_task_result,
                            "needs_input": needs_input,
                            "captcha": captcha_info,
                            "tokens": {"input": total_input_tokens, "output": total_output_tokens, "total": total_input_tokens + total_output_tokens},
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

                except Exception as e:  # noqa: BLE001
                    tool_output = f"Error: {e!s}"
                    trace.append({"step": i, "kind": "tool_result", "name": name, "is_error": True, "summary": tool_output})

                messages.append({"role": "tool", "tool_call_id": tc_id, "content": tool_output})

            if needs_input is not None:
                return {
                    "answer": "I need some information to continue filling the form. Please answer the questions below.",
                    "iterations": i + 1,
                    "stop_reason": "needs_input",
                    "trace": trace,
                    "screenshots": screenshots,
                    "scheduled_task": scheduled_task_result,
                    "needs_input": needs_input,
                    "tokens": {"input": total_input_tokens, "output": total_output_tokens, "total": total_input_tokens + total_output_tokens},
                }

        return {
            "answer": "Reached maximum iterations. The task may be too complex — try increasing max iterations or breaking it into smaller steps.",
            "iterations": self.max_iterations,
            "stop_reason": "max_iterations",
            "trace": trace,
            "screenshots": screenshots,
            "scheduled_task": scheduled_task_result,
            "tokens": {"input": total_input_tokens, "output": total_output_tokens, "total": total_input_tokens + total_output_tokens},
        }


# ── Training: text-only prompt synthesis (no vision — works when Ollama OOM) ──

async def generate_workflow_prompt_groq(
    steps: list[dict],
    label: str,
    goal: str,
    start_url: str,
    api_key: str,
    model: str,
) -> str:
    """Build automation prompt from recorded step metadata via Groq (no screenshots)."""
    from app.step_normalizer import format_step_line

    if not steps:
        raise ValueError("No steps provided")

    numbered = "\n\n".join(format_step_line(s, i) for i, s in enumerate(steps))
    system_msg = (
        "You are a browser automation expert. Given recorded user actions, "
        "write a clear automation prompt.\n\n"
        "Rules:\n"
        "- Use the provided START URL exactly — never localhost\n"
        "- ONE fill step per form field with the FINAL value only\n"
        "- Include scroll/navigation between sections if steps imply it\n"
        "- If form likely has reCAPTCHA, add: solve CAPTCHA via request_captcha_solve\n"
        "- Reference elements by visible labels/placeholder text, NOT CSS selectors\n\n"
        "Output format:\n"
        "WORKFLOW: <name>\n"
        "GOAL: <what this achieves>\n"
        "START URL: <url>\n\n"
        "STEPS:\n"
        "1. ...\n"
    )
    start_line = start_url or "(infer from steps — must not be localhost)"
    user_msg = (
        f"Workflow name: {label or 'Untitled'}\n"
        f"Goal: {goal or 'Automate the recorded task'}\n"
        f"START URL (required): {start_line}\n\n"
        f"Recorded actions:\n\n{numbered}\n\n"
        "Write the automation prompt now."
    )

    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            GROQ_API_URL,
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
                "temperature": 0.2,
            },
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        if resp.is_error:
            raise RuntimeError(f"Groq prompt synthesis failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        content = (data["choices"][0]["message"]["content"] or "").strip()
        if not content:
            raise RuntimeError("Groq returned an empty prompt")
        return content
