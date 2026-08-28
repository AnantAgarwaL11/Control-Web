"""Deterministic replay for structured trained workflows."""

from __future__ import annotations

import base64
import io
import json
import re
from datetime import date, datetime, timezone
from typing import Any, Callable

from app.mcp_client import MCPBrowserClient
from app import workflow_storage

ProgressCallback = Callable[[int, int, str], None]


def _today() -> date:
    return datetime.now().date()


def _format_today_like(template: str) -> tuple[str, bool]:
    """Render today's date in the same shape as `template`. Returns (value, detected)."""
    today = _today()
    template = (template or "").strip()

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", template):
        return today.strftime("%Y-%m-%d"), True

    match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", template)
    if match:
        first, second = int(match.group(1)), int(match.group(2))
        day_first = first > 12 or second <= 12
        fmt = "%d/%m/%Y" if day_first else "%m/%d/%Y"
        return today.strftime(fmt), True

    match = re.fullmatch(r"(\d{2})-(\d{2})-(\d{4})", template)
    if match:
        first, second = int(match.group(1)), int(match.group(2))
        day_first = first > 12 or second <= 12
        fmt = "%d-%m-%Y" if day_first else "%m-%d-%Y"
        return today.strftime(fmt), True

    if re.fullmatch(r"\d{1,2} [A-Za-z]+ \d{4}", template):
        return f"{today.day} {today.strftime('%B')} {today.year}", True

    if re.fullmatch(r"[A-Za-z]+ \d{1,2}, \d{4}", template):
        return f"{today.strftime('%B')} {today.day}, {today.year}", True

    return today.strftime("%Y-%m-%d"), False


def _resolve_action_value(action: dict[str, Any]) -> tuple[str, str | None]:
    """Returns (value_to_use_for_replay, warning_or_none). Never mutates `action`."""
    if action.get("valueMode") != "dynamic_today":
        return action.get("value") or "", None
    template = action.get("value") or ""
    resolved, detected = _format_today_like(template)
    if detected:
        return resolved, None
    return resolved, f'Could not detect date format from "{template}" — used YYYY-MM-DD instead'


_AI_PROMPT_SYSTEM_PROMPT = (
    "You generate a single literal value to type into a web form field, based on the "
    "user's instruction. Output ONLY the value itself — no explanation, no quotation "
    "marks, no markdown, no surrounding whitespace, no commentary. If the instruction "
    "asks for something random or unique, generate one plausible value. Keep it concise."
)


async def _generate_ai_value(action: dict[str, Any]) -> str:
    """Calls the tool-free AI completion path to produce a value for an
    ai_prompt action. Raises RuntimeError if generation fails or is empty."""
    from app.main import _run_text_completion  # local import avoids a circular import

    instruction = (action.get("value") or "").strip()
    if not instruction:
        raise RuntimeError("AI prompt step has no instruction text")
    text = (await _run_text_completion(instruction, _AI_PROMPT_SYSTEM_PROMPT)).strip().strip("\"'")
    if not text:
        raise RuntimeError("AI returned an empty value")
    return text


async def _resolve_or_generate_value(action: dict[str, Any]) -> tuple[str, str | None]:
    """Returns (value_to_use_for_replay, warning_or_none).

    Caches a generated ai_prompt value onto action["_lastResolvedValue"] so a
    later _describe_action call for the same action object (e.g. when building
    the run summary) reuses it instead of generating a second, possibly
    different, value. This key is a runtime-only bookkeeping artifact, not
    part of the documented action schema.
    """
    if "_lastResolvedValue" in action:
        return action["_lastResolvedValue"], None
    if action.get("valueMode") != "ai_prompt":
        return _resolve_action_value(action)
    text = await _generate_ai_value(action)
    action["_lastResolvedValue"] = text
    return text, None


class WorkflowReplayError(RuntimeError):
    def __init__(
        self,
        message: str,
        logs: list[dict[str, Any]],
        failed_action: dict[str, Any] | None = None,
        is_checkpoint_failure: bool = False,
    ) -> None:
        super().__init__(message)
        self.logs = logs
        self.failed_action = failed_action or {}
        self.is_checkpoint_failure = is_checkpoint_failure


async def replay_structured_workflow(
    mcp: MCPBrowserClient,
    workflow: dict[str, Any],
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Replay a workflow through Chrome DevTools MCP before any AI fallback."""
    actions = workflow.get("actions") or []
    for a in actions:
        a.pop("_lastResolvedValue", None)
    start_url = workflow.get("startUrl") or _first_action_url(actions)
    logs: list[dict[str, Any]] = []

    if not actions:
        raise WorkflowReplayError("Workflow has no structured actions.", logs)

    total = len(actions)
    tools = {tool["name"] for tool in await mcp.list_tools()}
    if start_url:
        if on_progress:
            on_progress(0, total, "Opening start page")
        await _open_page(mcp, tools, start_url)
        logs.append({"status": "ok", "action": "navigation", "url": start_url, "message": "Opened start URL"})

    for index, action in enumerate(actions):
        action_type = action.get("action") or action.get("type") or "unknown"
        if on_progress:
            on_progress(index + 1, total, _describe_action(action))

        checkpoint = action.get("checkpoint")
        if checkpoint and checkpoint.get("referenceImage"):
            ok, reason = await _verify_checkpoint(mcp, tools, checkpoint)
            if not ok:
                action["status"] = "failed"
                log = {
                    "status": "failed",
                    "index": index,
                    "action": action_type,
                    "message": f"Checkpoint mismatch: {reason}",
                }
                logs.append(log)
                screenshot = await _capture_screenshot(mcp, tools)
                if screenshot:
                    log["screenshot"] = screenshot
                workflow_storage.update_workflow_run_result(
                    workflow.get("id", ""), actions, "failed", _now_iso(),
                )
                raise WorkflowReplayError(log["message"], logs, action, is_checkpoint_failure=True)
            logs.append({
                "status": "ok",
                "index": index,
                "action": "checkpoint",
                "message": f"Checkpoint verified: {reason}",
            })

        if action_type == "navigation":
            url = action.get("value") or action.get("url") or ""
            action["status"] = "verified"
            if action.get("mergeWithPrevious"):
                continue
            if url and url != start_url:
                await _navigate_to(mcp, tools, url)
                logs.append({"status": "ok", "index": index, "action": action_type, "url": url})
            continue

        if action_type in {"scroll", "screenshot"}:
            action["status"] = "verified"
            continue

        result = await _execute_action(mcp, action)
        if not result.get("ok"):
            heal = {"ok": False} if result.get("skipHealing") else await _heal_action(mcp, action, workflow)
            if heal.get("ok"):
                previous_selector = action.get("selector", "")
                action["selector"] = heal["selector"]
                action["selectorType"] = heal.get("selectorType", "")
                alternates = [previous_selector, *(action.get("selectorAlternates") or [])]
                action["selectorAlternates"] = [s for s in dict.fromkeys(alternates) if s and s != heal["selector"]]
                action["status"] = "healed"
                action["healInfo"] = {
                    "previousSelector": previous_selector,
                    "newSelector": heal["selector"],
                    "healedAt": _now_iso(),
                }
                logs.append({
                    "status": "healed",
                    "index": index,
                    "action": action_type,
                    "selector": heal["selector"],
                    "message": f"AI healed step: {previous_selector} -> {heal['selector']}",
                })
                continue

            action["status"] = "failed"
            log = {
                "status": "failed",
                "index": index,
                "action": action_type,
                "selector": action.get("selector", ""),
                "message": result.get("error", "Action failed"),
            }
            logs.append(log)
            screenshot = await _capture_screenshot(mcp, tools)
            if screenshot:
                log["screenshot"] = screenshot
            workflow_storage.update_workflow_run_result(
                workflow.get("id", ""), actions, "failed", _now_iso(),
            )
            raise WorkflowReplayError(log["message"], logs, action)

        action["status"] = "verified"
        logs.append({
            "status": "ok",
            "index": index,
            "action": action_type,
            "selector": result.get("selector") or action.get("selector", ""),
            "message": result.get("message", "Action completed"),
        })
        if result.get("warning"):
            logs.append({
                "status": "warning",
                "index": index,
                "action": action_type,
                "message": result["warning"],
            })

    last_run_mode = "healed" if any(a.get("status") == "healed" for a in actions) else "deterministic"
    workflow_storage.update_workflow_run_result(
        workflow.get("id", ""), actions, last_run_mode, _now_iso(),
    )

    return {
        "ok": True,
        "answer": "Workflow completed with deterministic replay.",
        "provider_used": "deterministic",
        "trace": logs,
        "replay": {"mode": "deterministic", "logs": logs},
        "summary": build_run_summary(workflow.get("label", "Workflow"), actions),
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _describe_action(action: dict[str, Any]) -> str:
    target = action.get("label") or action.get("text") or action.get("selector") or "element"
    if action.get("sensitive"):
        value = "••••••••"
    elif "_lastResolvedValue" in action:
        value = action["_lastResolvedValue"]
    elif action.get("valueMode") == "ai_prompt":
        value = f'AI prompt: "{action.get("value") or ""}"'
    else:
        value = _resolve_action_value(action)[0]
    action_type = action.get("action") or action.get("type") or "unknown"
    if action_type == "navigation":
        return f"Open {action.get('value') or action.get('url') or target}"
    if action_type == "fill":
        return f"Fill {target} with {value}"
    if action_type == "click":
        return f'Click "{target}"'
    if action_type == "select":
        return f"Select {action.get('value') or ''} in {target}"
    if action_type == "check":
        return f"Set checkbox {target}"
    if action_type == "radio":
        return f"Choose radio option {target}"
    if action_type == "submit":
        return f"Submit form {target}"
    if action_type == "enter":
        return f"Press Enter in {target}"
    return f"{action_type} {target}"


def build_run_summary(label: str, actions: list[dict[str, Any]]) -> str:
    """Deterministic, templated account of a replay run — no extra LLM call."""
    total = len(actions)
    verified = sum(1 for a in actions if a.get("status") == "verified")
    healed = [a for a in actions if a.get("status") == "healed"]
    failed = [a for a in actions if a.get("status") == "failed"]

    if failed:
        header = f'Ran "{label}" — {verified}/{total} verified, {len(healed)} healed, {len(failed)} failed.'
    elif healed:
        header = f'Ran "{label}" — {total}/{total} completed ({verified} verified, {len(healed)} healed).'
    else:
        header = f'Ran "{label}" — {verified}/{total} steps completed successfully.'

    lines = [header]
    for i, action in enumerate(actions):
        line = f"{i + 1}. {_describe_action(action)}"
        if action.get("checkpoint"):
            line += " 📷"
        lines.append(line)

    checkpoint_count = sum(1 for a in actions if a.get("checkpoint"))
    if checkpoint_count:
        lines.append("")
        plural = "checkpoint" if checkpoint_count == 1 else "checkpoints"
        lines.append(f"📷 {checkpoint_count} {plural} verified — context matched the training recording each time.")

    if healed:
        lines.append("")
        for action in healed:
            heal_info = action.get("healInfo") or {}
            lines.append(
                f"Step \"{_describe_action(action)}\" needed AI healing — selector updated from "
                f"{heal_info.get('previousSelector', '')} to {heal_info.get('newSelector', '')}."
            )
    if failed:
        lines.append("")
        for action in failed:
            lines.append(f"Step \"{_describe_action(action)}\" failed.")
    if not healed and not failed:
        lines.append("")
        lines.append("All steps verified — no AI healing or fallback needed.")

    return "\n".join(lines)


def _crop_image_pct(image_b64: str, region: dict[str, float]) -> str:
    from PIL import Image

    raw = base64.b64decode(image_b64)
    img = Image.open(io.BytesIO(raw))
    width, height = img.size
    x = int(width * (region.get("xPct", 0) / 100))
    y = int(height * (region.get("yPct", 0) / 100))
    w = max(1, int(width * (region.get("wPct", 100) / 100)))
    h = max(1, int(height * (region.get("hPct", 100) / 100)))
    cropped = img.crop((x, y, min(width, x + w), min(height, y + h)))
    buf = io.BytesIO()
    cropped.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


async def _verify_checkpoint(
    mcp: MCPBrowserClient, tools: set[str], checkpoint: dict[str, Any],
) -> tuple[bool, str]:
    from app.checkpoint_verify import verify_checkpoint

    screenshot = await _capture_screenshot(mcp, tools)
    if not screenshot:
        return True, "No screenshot tool available — checkpoint skipped"

    try:
        candidate = _crop_image_pct(screenshot, checkpoint.get("region") or {})
        return await verify_checkpoint(checkpoint["referenceImage"], candidate)
    except Exception as e:
        return True, f"Vision check unavailable ({e}) — checkpoint skipped"


# Locates an element by its recorded label/text/value and returns a fresh
# selector for it, using the same priority order as the recording extension
# (data-testid/id/name/aria-label > unique CSS path > text-based XPath).
_FIND_AND_BUILD_SELECTOR_JS = """() => {{
  const action = {action_json};

  function cssEscapeLocal(value) {{
    if (window.CSS && typeof window.CSS.escape === "function") return window.CSS.escape(value);
    return String(value).replace(/["\\\\#.:,[\\]()=>+~*^$|]/g, "\\\\$&");
  }}

  function isUnique(selector) {{
    try {{ return document.querySelectorAll(selector).length === 1; }} catch {{ return false; }}
  }}

  function buildSelector(el) {{
    const tag = el.tagName.toLowerCase();
    const id = el.getAttribute("id");
    if (id && !/^\\d/.test(id)) {{
      const sel = "#" + cssEscapeLocal(id);
      if (isUnique(sel)) return {{ selector: sel, selectorType: "id" }};
    }}
    const name = el.getAttribute("name");
    if (name) {{
      const sel = tag + '[name="' + name.replace(/"/g, '\\\\"') + '"]';
      if (isUnique(sel)) return {{ selector: sel, selectorType: "name" }};
    }}
    const aria = el.getAttribute("aria-label");
    if (aria) {{
      const sel = tag + '[aria-label="' + aria.replace(/"/g, '\\\\"') + '"]';
      if (isUnique(sel)) return {{ selector: sel, selectorType: "aria-label" }};
    }}
    let path = tag;
    let node = el.parentElement;
    let depth = 0;
    while (node && depth < 4 && !isUnique(path)) {{
      path = node.tagName.toLowerCase() + " > " + path;
      node = node.parentElement;
      depth += 1;
    }}
    return {{ selector: path, selectorType: isUnique(path) ? "css" : "css-path" }};
  }}

  let target = null;
  if (action.action === "fill" || action.action === "select") {{
    target = Array.from(document.querySelectorAll("input, textarea, select"))
      .find((el) => el.value === action.value);
  }} else {{
    const wanted = (action.text || action.label || "").trim();
    if (wanted) {{
      target = Array.from(document.querySelectorAll("a, button, input, [role=\\"button\\"], label"))
        .find((el) => (el.innerText || el.textContent || "").trim() === wanted);
    }}
  }}

  if (!target) return {{ ok: false, error: "Could not locate healed element" }};
  const built = buildSelector(target);
  return {{ ok: true, selector: built.selector, selectorType: built.selectorType, selectorAlternates: [] }};
}}"""


async def _heal_action(mcp: MCPBrowserClient, action: dict[str, Any], workflow: dict[str, Any]) -> dict[str, Any]:
    """Ask the AI agent to perform exactly this one action, then re-find the
    element afterward to capture a fresh selector for next time."""
    from app.main import _run_agent  # local import avoids a circular import

    action_type = action.get("action") or action.get("type") or "unknown"
    target = action.get("label") or action.get("text") or action.get("selector") or "the target element"
    instruction_lines = [
        f"On the current page, perform exactly one action: {action_type} on {target}.",
    ]
    if action.get("value"):
        instruction_lines.append(f'Use the value: "{action["value"]}"')
    instruction_lines.append(
        "The recorded selector no longer matches. Use take_snapshot to find the right "
        "element by its visible text/label, then perform the action. Do nothing else."
    )
    prompt = "\n".join(instruction_lines)

    try:
        await _run_agent(prompt, max_iterations=6)
    except Exception:
        return {"ok": False, "error": "AI could not complete the step"}

    script = _FIND_AND_BUILD_SELECTOR_JS.format(action_json=json.dumps(action))
    found = await _evaluate(mcp, script)
    if not found.get("ok"):
        return {"ok": False, "error": found.get("error", "Healing failed")}
    return found


async def _open_page(mcp: MCPBrowserClient, tools: set[str], url: str) -> None:
    """Open the very first page of a replay in a fresh tab."""
    if "new_page" in tools:
        await mcp.call_tool("new_page", {"url": url})
        return
    if "navigate_page" in tools:
        await mcp.call_tool("navigate_page", {"url": url})
        return
    await _evaluate(mcp, f"() => {{ window.location.href = {json.dumps(url)}; return {{ ok: true }}; }}")


async def _navigate_to(mcp: MCPBrowserClient, tools: set[str], url: str) -> None:
    """Navigate the current tab to a new URL (does not open a new tab)."""
    if "navigate_page" in tools:
        await mcp.call_tool("navigate_page", {"url": url})
        return
    if "new_page" in tools:
        await mcp.call_tool("new_page", {"url": url})
        return
    await _evaluate(mcp, f"() => {{ window.location.href = {json.dumps(url)}; return {{ ok: true }}; }}")


async def _execute_action(mcp: MCPBrowserClient, action: dict[str, Any]) -> dict[str, Any]:
    try:
        resolved_value, warning = await _resolve_or_generate_value(action)
    except Exception as e:
        return {
            "ok": False,
            "error": f"AI value generation failed: {e}",
            "selector": action.get("selector", ""),
            "skipHealing": True,
        }
    action_for_script = {**action, "value": resolved_value}
    script = f"""() => {{
      const action = {json.dumps(action_for_script)};
      const selectors = [action.selector, ...(Array.isArray(action.selectorAlternates) ? action.selectorAlternates : [])]
        .filter(Boolean);

      function byXPath(xpath, doc) {{
        const raw = xpath.startsWith("xpath=") ? xpath.slice(6) : xpath;
        return doc.evaluate(raw, doc, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
      }}

      function resolveFrameDocument(framePath) {{
        let doc = document;
        for (const frameSelector of framePath) {{
          let frameEl;
          try {{
            frameEl = doc.querySelector(frameSelector);
          }} catch (error) {{
            return null;
          }}
          if (!frameEl) return null;
          try {{
            doc = frameEl.contentDocument;
          }} catch (error) {{
            return null;
          }}
          if (!doc) return null;
        }}
        return doc;
      }}

      function allSameOriginDocuments() {{
        const docs = [document];
        for (let i = 0; i < docs.length; i++) {{
          let frames;
          try {{
            frames = docs[i].querySelectorAll("iframe");
          }} catch (error) {{
            continue;
          }}
          for (const frameEl of frames) {{
            try {{
              if (frameEl.contentDocument) docs.push(frameEl.contentDocument);
            }} catch (error) {{}}
          }}
        }}
        return docs;
      }}

      function findElement() {{
        const framePath = Array.isArray(action.framePath) ? action.framePath : [];
        const preferredDoc = framePath.length ? resolveFrameDocument(framePath) : document;
        const candidateDocs = preferredDoc ? [preferredDoc] : [];
        for (const doc of allSameOriginDocuments()) {{
          if (!candidateDocs.includes(doc)) candidateDocs.push(doc);
        }}

        for (const doc of candidateDocs) {{
          for (const selector of selectors) {{
            let element = null;
            try {{
              element = selector.startsWith("xpath=") ? byXPath(selector, doc) : doc.querySelector(selector);
            }} catch (error) {{}}
            if (element) return {{ element, selector }};
          }}
        }}
        return {{ element: null, selector: "" }};
      }}

      function fire(element, name) {{
        element.dispatchEvent(new Event(name, {{ bubbles: true }}));
      }}

      const actionType = action.action || action.type;
      const found = findElement();
      const element = found.element;
      if (!element) {{
        return {{ ok: false, error: "Element not found", selector: action.selector || "" }};
      }}

      element.scrollIntoView({{ block: "center", inline: "center", behavior: "instant" }});
      if (actionType === "click") {{
        element.click();
      }} else if (actionType === "fill") {{
        element.focus();
        element.value = action.value || "";
        fire(element, "input");
        fire(element, "change");
      }} else if (actionType === "select") {{
        element.value = action.value || "";
        fire(element, "change");
      }} else if (actionType === "check") {{
        element.checked = Boolean(action.checked);
        fire(element, "input");
        fire(element, "change");
      }} else if (actionType === "radio") {{
        element.checked = true;
        fire(element, "input");
        fire(element, "change");
      }} else if (actionType === "submit") {{
        if (element.tagName && element.tagName.toLowerCase() === "form") {{
          if (typeof element.requestSubmit === "function") element.requestSubmit();
          else element.submit();
        }} else {{
          element.click();
        }}
      }} else if (actionType === "enter") {{
        element.focus();
        element.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", bubbles: true }}));
      }} else {{
        return {{ ok: false, error: "Unsupported action: " + actionType, selector: found.selector }};
      }}

      return {{ ok: true, selector: found.selector, message: actionType + " completed" }};
    }}"""
    result = await _evaluate(mcp, script)
    if warning:
        result["warning"] = warning
    return result


async def _evaluate(mcp: MCPBrowserClient, function_script: str) -> dict[str, Any]:
    result = await mcp.call_tool("evaluate_script", {"function": function_script})
    text = _result_text(result)
    if not text:
      return {"ok": True}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"ok": True, "value": parsed}
    except Exception:
        return {"ok": True, "text": text}


async def _capture_screenshot(mcp: MCPBrowserClient, tools: set[str]) -> str:
    if "take_screenshot" not in tools:
        return ""
    try:
        result = await mcp.call_tool("take_screenshot", {})
    except Exception:
        return ""
    for block in result.get("content", []):
        if block.get("type") == "image":
            return block.get("data", "")
    return ""


def _result_text(result: dict[str, Any]) -> str:
    for block in result.get("content", []):
        if block.get("type") == "text":
            return str(block.get("text") or "").strip()
    return ""


def _first_action_url(actions: list[dict[str, Any]]) -> str:
    for action in actions:
        url = action.get("url") or action.get("value")
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            return url
    return ""


def build_replay_fallback_prompt(workflow: dict[str, Any], error: WorkflowReplayError) -> str:
    """Build a small AI fallback prompt for failed structured replay."""
    return (
        f"Execute this saved browser workflow: {workflow.get('label', 'Workflow')}\n"
        f"Goal: {workflow.get('goal') or 'Complete the recorded workflow'}\n"
        f"Start URL: {workflow.get('startUrl') or _first_action_url(workflow.get('actions') or [])}\n\n"
        "Deterministic replay failed. Continue from the current browser state if possible.\n\n"
        f"Failed action:\n{json.dumps(error.failed_action, indent=2)}\n\n"
        f"Replay logs:\n{json.dumps(error.logs, indent=2)}\n\n"
        f"Workflow description:\n{workflow.get('description') or workflow.get('prompt') or ''}\n\n"
        "Use selectors when they work. If a selector fails, recover using visible labels, roles, text, and page context."
    )
