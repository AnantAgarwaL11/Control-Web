"""Gemini-driven agent loop: turn a natural-language prompt into a sequence of MCP tool calls."""

from __future__ import annotations

from typing import Any

from google import genai
from google.genai import types

from app.mcp_client import MCPBrowserClient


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
- Once the CAPTCHA is solved and the user submits, the page will change and you can continue.

IMPORTANT:
- ALWAYS use new_page instead of navigate_page for fresh navigation.
- Prefer take_snapshot over take_screenshot (faster, more accurate).
- Never guess UIDs — always get them from the latest snapshot.
- When user asks to schedule something, ALWAYS call create_schedule immediately.
- For prices/data needing precision, use evaluate_script to extract exact DOM text."""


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
        else:
            cleaned[k] = v
    if cleaned.get("type") == "object" and "properties" not in cleaned:
        cleaned["properties"] = {}
    return cleaned


def _extract_screenshots(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pull image blocks out of an MCP result so we can return them to the caller."""
    return [
        {"data": b["data"], "mime_type": b.get("mimeType", b.get("mime_type", "image/png"))}
        for b in blocks
        if b.get("type") == "image" and b.get("data")
    ]


def _summarize_blocks(blocks: list[dict[str, Any]]) -> str:
    """Flatten MCP result blocks into a string for Gemini. Images are noted but not inlined."""
    parts: list[str] = []
    for b in blocks:
        if b["type"] == "text":
            parts.append(b["text"])
        elif b["type"] == "image":
            parts.append(f"[screenshot captured — {b.get('mimeType', b.get('mime_type', 'image/png'))}]")
        elif b["type"] == "resource" and b.get("text"):
            parts.append(b["text"])
        else:
            parts.append(f"<{b['type']}>")
    return "\n".join(parts) if parts else "(no output)"


HISTORY_COMPRESS_THRESHOLD = 10  # compress when conversation exceeds this many messages
HISTORY_KEEP_RECENT = 6          # always keep the last N messages uncompressed


async def _compress_history(
    history: list[dict[str, Any]],
    client: genai.Client,
    model: str,
) -> list[types.Content]:
    """Convert DB message history to Gemini Contents, compressing old messages if needed."""
    if not history:
        return []

    # Only keep text content for context — skip screenshots/traces to save tokens
    def to_content(msg: dict[str, Any]) -> types.Content:
        role = "user" if msg["role"] == "user" else "model"
        text = msg.get("content") or "(empty)"
        return types.Content(role=role, parts=[types.Part(text=text)])

    def deduplicate_roles(contents: list[types.Content]) -> list[types.Content]:
        """Gemini rejects consecutive same-role messages — merge them."""
        if not contents:
            return contents
        merged: list[types.Content] = [contents[0]]
        for c in contents[1:]:
            if c.role == merged[-1].role:
                # Merge parts into the previous content
                existing_text = merged[-1].parts[0].text if merged[-1].parts else ""
                new_text = c.parts[0].text if c.parts else ""
                merged[-1] = types.Content(
                    role=c.role,
                    parts=[types.Part(text=f"{existing_text}\n{new_text}".strip())],
                )
            else:
                merged.append(c)
        return merged

    if len(history) <= HISTORY_COMPRESS_THRESHOLD:
        return deduplicate_roles([to_content(m) for m in history])

    # Split: compress old messages, keep recent ones fresh
    old = history[:-HISTORY_KEEP_RECENT]
    recent = history[-HISTORY_KEEP_RECENT:]

    conversation_text = "\n".join(
        f"{m['role'].upper()}: {m.get('content', '')}" for m in old
    )
    try:
        summary_resp = await client.aio.models.generate_content(
            model=model,
            contents=[types.Content(role="user", parts=[types.Part(
                text=(
                    "Summarize the following conversation into a compact paragraph. "
                    "Preserve all key facts, URLs, usernames, decisions, and task details. "
                    "Be concise but complete:\n\n" + conversation_text
                )
            )])],
        )
        summary_text = summary_resp.candidates[0].content.parts[0].text
    except Exception:  # noqa: BLE001
        # If summarisation fails, just truncate old messages
        summary_text = f"[Earlier conversation with {len(old)} messages — summary unavailable]"

    summary_content = types.Content(
        role="user",
        parts=[types.Part(text=f"[Conversation summary — earlier context]: {summary_text}")],
    )
    # Add a model acknowledgement so roles alternate correctly
    ack_content = types.Content(
        role="model",
        parts=[types.Part(text="Understood. I have the context from our earlier conversation.")],
    )
    return deduplicate_roles([summary_content, ack_content, *[to_content(m) for m in recent]])


_CAPTCHA_TOOL = {
    "name": "request_captcha_solve",
    "description": (
        "Call this immediately when a CAPTCHA appears on the page. "
        "This notifies the user via a Windows notification and in-app popup to solve it manually in Chrome. "
        "After calling this, use wait_for with timeout=60000 to wait for the page to change after they solve it."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "captcha_type": {"type": "string", "description": "Type of CAPTCHA e.g. reCAPTCHA, hCaptcha, image puzzle"},
            "instruction": {"type": "string", "description": "Clear instruction shown to the user, e.g. 'Please solve the reCAPTCHA on the form page and click Submit'"},
        },
        "required": ["instruction"],
    },
}

_KB_REQUEST_TOOL = {
    "name": "request_user_input",
    "description": (
        "Use this when you need information from the user that is not in the knowledge base. "
        "This shows a popup modal IN the Web Control chat UI — the user sees it immediately no matter which page they are on. "
        "Prefer this over ask_user_in_browser. After the user answers, you will be called again to continue. "
        "List ALL missing fields at once so the user only sees one popup."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "fields": {
                "type": "array",
                "description": "List of fields to ask the user about",
                "items": {
                    "type": "object",
                    "properties": {
                        "field_name": {"type": "string", "description": "The form field label shown to user"},
                        "question": {"type": "string", "description": "Question to ask the user"},
                        "kb_key": {"type": "string", "description": "Knowledge base key to save the answer (e.g. professional.linkedin_url, custom.resume_path)"},
                    },
                    "required": ["field_name", "question", "kb_key"],
                },
            },
            "partial_message": {"type": "string", "description": "Brief message explaining what has been filled so far"},
        },
        "required": ["fields"],
    },
}

_KB_GET_TOOL = {
    "name": "get_knowledge_base",
    "description": "Retrieve the user's personal/professional knowledge base. Call this FIRST before filling any form.",
    "parameters": {"type": "object", "properties": {}},
}

_KB_SAVE_TOOL = {
    "name": "save_to_knowledge_base",
    "description": "Save a new piece of information to the user's knowledge base for future use.",
    "parameters": {
        "type": "object",
        "properties": {
            "key": {"type": "string", "description": "Dot-notation key like 'personal.phone', 'professional.company', or 'custom.cover_letter'"},
            "value": {"type": "string", "description": "The value to store"},
        },
        "required": ["key", "value"],
    },
}

_KB_ASK_TOOL = {
    "name": "ask_user_in_browser",
    "description": (
        "Show a native popup dialog on the CURRENT tab (the form page) asking the user for information. "
        "Use this when a required form field is not in the knowledge base. "
        "Make sure you have selected_page to the form tab before calling this — the popup appears there. "
        "The user switches to that Chrome tab, answers the popup, and you get their answer back."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "field_name": {"type": "string", "description": "The form field label (e.g. 'Cover Letter', 'Years of Experience')"},
            "question": {"type": "string", "description": "The question to show the user in the popup"},
        },
        "required": ["field_name", "question"],
    },
}

_SCHEDULE_TOOL = {
    "name": "create_schedule",
    "description": (
        "Create a scheduled task to run this browser automation at a specific time. "
        "Call this when the user asks to schedule, repeat, automate, or run something daily/weekly/at a time."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "label": {"type": "string", "description": "Short name for the task"},
            "prompt": {"type": "string", "description": "The exact browser automation instruction to run on schedule"},
            "schedule_type": {"type": "string", "enum": ["once", "daily", "cron"], "description": "once=specific datetime, daily=every day at a time, cron=custom cron expression"},
            "run_at": {"type": "string", "description": "ISO datetime for 'once' (e.g. 2026-05-01T21:00:00), or HH:MM for 'daily' (e.g. 21:00)"},
            "cron_expr": {"type": "string", "description": "Cron expression for 'cron' type (e.g. '0 21 * * *' for 9 PM daily)"},
            "timezone": {"type": "string", "description": "Timezone string, default Asia/Kolkata"},
        },
        "required": ["label", "prompt", "schedule_type"],
    },
}


class BrowserAgent:
    def __init__(
        self,
        mcp: MCPBrowserClient,
        client: genai.Client,
        model: str,
        max_iterations: int = 30,
    ) -> None:
        self.mcp = mcp
        self.client = client
        self.model = model
        self.max_iterations = max_iterations

    async def run(
        self,
        prompt: str,
        system_prompt: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        tools = await self.mcp.list_tools()
        function_declarations = [
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": _clean_schema(t["input_schema"]),
            }
            for t in tools
        ]
        # Add virtual tools: schedule + knowledge base
        function_declarations.extend([_SCHEDULE_TOOL, _KB_GET_TOOL, _KB_SAVE_TOOL, _KB_ASK_TOOL, _KB_REQUEST_TOOL, _CAPTCHA_TOOL])
        gemini_tools = [types.Tool(function_declarations=function_declarations)]
        config = types.GenerateContentConfig(
            tools=gemini_tools,
            system_instruction=system_prompt or DEFAULT_SYSTEM_PROMPT,
        )

        # Build contents from compressed history + current prompt
        compressed = await _compress_history(history or [], self.client, self.model)
        contents: list[types.Content] = [
            *compressed,
            types.Content(role="user", parts=[types.Part(text=prompt)]),
        ]
        trace: list[dict[str, Any]] = []
        screenshots: list[dict[str, Any]] = []
        scheduled_task_result: dict[str, Any] | None = None
        needs_input: list[dict[str, Any]] | None = None
        total_input_tokens = 0
        total_output_tokens = 0

        for i in range(self.max_iterations):
            resp = await self.client.aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )

            # Accumulate token usage
            if resp.usage_metadata:
                total_input_tokens += getattr(resp.usage_metadata, "prompt_token_count", 0) or 0
                total_output_tokens += getattr(resp.usage_metadata, "candidates_token_count", 0) or 0

            candidate = resp.candidates[0]
            assistant_content = candidate.content

            # Gemini can return None content when safety filters block the response
            if assistant_content is None or not assistant_content.parts:
                finish_reason = str(candidate.finish_reason)
                return {
                    "answer": f"The response was blocked or empty (reason: {finish_reason}). Try rephrasing your request.",
                    "iterations": i + 1,
                    "stop_reason": finish_reason,
                    "trace": trace,
                    "screenshots": screenshots,
                    "scheduled_task": scheduled_task_result,
                    "tokens": {"input": total_input_tokens, "output": total_output_tokens, "total": total_input_tokens + total_output_tokens},
                }

            contents.append(assistant_content)

            text_parts: list[str] = []
            function_calls: list[Any] = []
            for part in assistant_content.parts or []:
                if getattr(part, "function_call", None):
                    function_calls.append(part.function_call)
                elif getattr(part, "text", None):
                    text_parts.append(part.text)

            for t in text_parts:
                trace.append({"step": i, "kind": "assistant_text", "text": t})

            if not function_calls:
                return {
                    "answer": "\n".join(text_parts).strip(),
                    "iterations": i + 1,
                    "stop_reason": str(candidate.finish_reason),
                    "trace": trace,
                    "screenshots": screenshots,
                    "scheduled_task": scheduled_task_result,
                    "needs_input": needs_input,
                    "tokens": {"input": total_input_tokens, "output": total_output_tokens, "total": total_input_tokens + total_output_tokens},
                }

            response_parts: list[types.Part] = []
            for fc in function_calls:
                args = dict(fc.args) if fc.args else {}
                trace.append({"step": i, "kind": "tool_use", "name": fc.name, "input": args})
                try:
                    # Intercept virtual tools before forwarding to MCP
                    if fc.name == "create_schedule":
                        task = await _handle_create_schedule(args)
                        scheduled_task_result = task
                        summary = f"Scheduled task created: {task.get('label')} — {task.get('schedule_type')} at {task.get('run_at') or task.get('cron_expr')}"
                        response_payload: dict[str, Any] = {"is_error": False, "output": summary}
                        trace.append({"step": i, "kind": "tool_result", "name": fc.name, "is_error": False, "summary": summary})

                    elif fc.name == "request_user_input":
                        fields = args.get("fields", [])
                        partial_message = args.get("partial_message", "I need some information to continue.")
                        needs_input = fields
                        summary = f"Requesting user input for {len(fields)} field(s)"
                        response_payload = {"is_error": False, "output": summary}
                        trace.append({"step": i, "kind": "tool_result", "name": fc.name, "is_error": False, "summary": summary})

                    elif fc.name == "get_knowledge_base":
                        from app import knowledge as kb
                        data = kb.load()
                        summary = f"Knowledge base loaded:\n{kb.to_prompt_block()}"
                        response_payload = {"is_error": False, "output": summary, "data": data}
                        trace.append({"step": i, "kind": "tool_result", "name": fc.name, "is_error": False, "summary": f"{len(kb.get_flat())} entries loaded"})

                    elif fc.name == "save_to_knowledge_base":
                        from app import knowledge as kb
                        key = args.get("key", "")
                        value = args.get("value", "")
                        kb.upsert(key, value)
                        summary = f"Saved to knowledge base: {key} = {value}"
                        response_payload = {"is_error": False, "output": summary}
                        trace.append({"step": i, "kind": "tool_result", "name": fc.name, "is_error": False, "summary": summary})

                    elif fc.name == "ask_user_in_browser":
                        field_name = args.get("field_name", "field")
                        question = args.get("question", f"What should I enter for '{field_name}'?")
                        js = f"() => window.prompt('Web Control needs your input for \"{field_name}\":\\n\\n{question}')"
                        result = await self.mcp.call_tool("evaluate_script", {"function": js})
                        answer_blocks = _summarize_blocks(result["content"])
                        user_answer = answer_blocks.strip() if answer_blocks and answer_blocks != "(no output)" else ""
                        if user_answer and user_answer.lower() not in ("null", "none", "undefined"):
                            summary = f"User answered '{field_name}': {user_answer}"
                        else:
                            summary = f"User cancelled or left '{field_name}' blank"
                            user_answer = ""
                        response_payload = {"is_error": False, "output": summary, "answer": user_answer}
                        trace.append({"step": i, "kind": "tool_result", "name": fc.name, "is_error": False, "summary": summary})

                    elif fc.name == "request_captcha_solve":
                        instruction = args.get("instruction", "Please solve the CAPTCHA in Chrome and click Submit.")
                        captcha_type = args.get("captcha_type", "CAPTCHA")
                        captcha_info = {"instruction": instruction, "captcha_type": captcha_type}
                        from app.notify import send_windows_toast
                        send_windows_toast(
                            title=f"🔒 {captcha_type} detected — solve it in Chrome",
                            message=f"{instruction}\nThen click 'CAPTCHA Solved' in Web Control to continue.",
                        )
                        summary = f"User notified to solve {captcha_type}."
                        response_payload = {"is_error": False, "output": summary}
                        trace.append({"step": i, "kind": "tool_result", "name": fc.name, "is_error": False, "summary": summary})
                        # Return immediately — frontend will send a new message once user clicks "Solved"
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
                        result = await self.mcp.call_tool(fc.name, args)
                        # Extract any screenshots before summarising
                        imgs = _extract_screenshots(result["content"])
                        if imgs:
                            for img in imgs:
                                screenshots.append({"step": i, "tool": fc.name, **img})
                        summary = _summarize_blocks(result["content"])
                        response_payload = {
                            "is_error": result["is_error"],
                            "output": summary,
                        }
                        trace.append({
                            "step": i,
                            "kind": "tool_result",
                            "name": fc.name,
                            "is_error": result["is_error"],
                            "summary": summary[:500],
                        })
                except Exception as e:  # noqa: BLE001
                    response_payload = {"is_error": True, "output": f"Error: {e!s}"}
                    trace.append({
                        "step": i,
                        "kind": "tool_result",
                        "name": fc.name,
                        "is_error": True,
                        "summary": f"exception: {e!s}",
                    })

                response_parts.append(
                    types.Part.from_function_response(name=fc.name, response=response_payload)
                )

            contents.append(types.Content(role="user", parts=response_parts))

            # If agent requested user input, stop the loop and return immediately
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


async def _handle_create_schedule(args: dict[str, Any]) -> dict[str, Any]:
    """Handle the virtual create_schedule tool call by delegating to the scheduler."""
    from app import scheduler as sched
    return sched.create_task(
        prompt=args.get("prompt", ""),
        schedule_type=args.get("schedule_type", "daily"),
        run_at=args.get("run_at"),
        cron_expr=args.get("cron_expr"),
        timezone=args.get("timezone", "Asia/Kolkata"),
        label=args.get("label", ""),
    )
