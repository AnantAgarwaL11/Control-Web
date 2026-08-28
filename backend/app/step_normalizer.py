"""
Normalize raw recorder steps into a clean workflow trace.

Industry pattern (RPA / semantic recording): collapse keystroke-level noise into
one completion event per field, drop recorder UI actions, and pick a real
START URL from the first meaningful page — not localhost or the Train UI.
"""

from __future__ import annotations

import re
import json
from typing import Any
from urllib.parse import urlparse

# Hosts never included in exported workflows (Web Control app + local dev)
_IGNORED_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0"})

# Button/label substrings from the Web Control Train UI (recorded before switching tabs)
_NOISE_LABEL_RE = re.compile(
    r"start\s*recording|stop\s*&\s*generate|preview\s*captures|"
    r"save\s*workflow|discard|web\s*control|^\s*▶\s*|^\s*■\s*",
    re.I,
)


def _hostname(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def is_ignored_url(url: str) -> bool:
    if not url:
        return False
    host = _hostname(url)
    return host in _IGNORED_HOSTS or host.endswith(".local")


def is_noise_event(event: dict[str, Any]) -> bool:
    """Drop steps on local Web Control pages or obvious Train UI controls."""
    url = event.get("url") or ""
    if url and is_ignored_url(url):
        return True
    label = (event.get("label") or "").strip()
    if label and _NOISE_LABEL_RE.search(label):
        return True
    return False


def _field_key(event: dict[str, Any]) -> str:
    """Stable key for merging fills on the same control."""
    selector = (event.get("selector") or "").strip()
    if selector:
        return f"sel:{selector}@{_hostname(event.get('url') or '')}"
    label = (event.get("label") or "").strip().lower()
    return f"lbl:{label}@{_hostname(event.get('url') or '')}"


def _same_field(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.get("type") == "fill" and b.get("type") == "fill":
        return _field_key(a) == _field_key(b)
    if a.get("type") == "click" and b.get("type") == "click":
        return (
            (a.get("label") or "").strip().lower() == (b.get("label") or "").strip().lower()
            and _hostname(a.get("url") or "") == _hostname(b.get("url") or "")
        )
    return False


def _click_targets_fill_field(click_evt: dict[str, Any], fill_evt: dict[str, Any]) -> bool:
    """Focus click on an input immediately before typing."""
    if click_evt.get("type") != "click" or fill_evt.get("type") != "fill":
        return False
    if _hostname(click_evt.get("url") or "") != _hostname(fill_evt.get("url") or ""):
        return False
    c_label = (click_evt.get("label") or "").strip().lower()
    f_label = (fill_evt.get("label") or "").strip().lower()
    if c_label and f_label and c_label == f_label:
        return True
    c_sel = (click_evt.get("selector") or "").strip()
    f_sel = (fill_evt.get("selector") or "").strip()
    return bool(c_sel and f_sel and c_sel == f_sel)


def infer_start_url(steps: list[dict[str, Any]]) -> str:
    """First real page URL in the cleaned trace (keeps #fragment e.g. #contact)."""
    for step in steps:
        url = (step.get("event") or {}).get("url") or ""
        if url and not is_ignored_url(url):
            return url
    return ""


def normalize_steps(raw_steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Returns (cleaned_steps, meta).

    meta keys: startUrl, rawCount, cleanedCount, droppedCount
    """
    raw_count = len(raw_steps)

    # 1) Remove noise (localhost train UI, recorder buttons)
    kept: list[dict[str, Any]] = []
    for step in raw_steps:
        evt = step.get("event") or {}
        if is_noise_event(evt):
            continue
        kept.append(step)

    deduped = _merge_and_trim(kept)
    meta = {
        "startUrl": infer_start_url(deduped),
        "rawCount": raw_count,
        "cleanedCount": len(deduped),
        "droppedCount": raw_count - len(deduped),
        "filterMode": "full",
    }
    return deduped, meta


def normalize_steps_light(raw_steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fallback: only drop localhost URLs, still merge duplicate fills."""
    raw_count = len(raw_steps)
    kept = [
        s for s in raw_steps
        if not is_ignored_url((s.get("event") or {}).get("url") or "")
    ]
    deduped = _merge_and_trim(kept)
    return deduped, {
        "startUrl": infer_start_url(deduped),
        "rawCount": raw_count,
        "cleanedCount": len(deduped),
        "droppedCount": raw_count - len(deduped),
        "filterMode": "light",
    }


def _merge_and_trim(kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for step in kept:
        evt = step.get("event") or {}
        if (
            merged
            and evt.get("type") == "fill"
            and (merged[-1].get("event") or {}).get("type") == "fill"
            and _same_field(merged[-1]["event"], evt)
        ):
            merged[-1] = step
            continue
        merged.append(step)

    trimmed: list[dict[str, Any]] = []
    i = 0
    while i < len(merged):
        if (
            i + 1 < len(merged)
            and (merged[i].get("event") or {}).get("type") == "click"
            and (merged[i + 1].get("event") or {}).get("type") == "fill"
            and _click_targets_fill_field(merged[i]["event"], merged[i + 1]["event"])
        ):
            trimmed.append(merged[i + 1])
            i += 2
            continue
        trimmed.append(merged[i])
        i += 1

    deduped: list[dict[str, Any]] = []
    for step in trimmed:
        evt = step.get("event") or {}
        if (
            deduped
            and evt.get("type") == "click"
            and (deduped[-1].get("event") or {}).get("type") == "click"
            and _same_field(deduped[-1]["event"], evt)
        ):
            continue
        deduped.append(step)

    # Collapse consecutive navigation events that point at the same URL
    # (e.g. "content_script_ready" + "page_load" fired for one page load)
    # so replay doesn't open/navigate to the same page multiple times.
    final: list[dict[str, Any]] = []
    for step in deduped:
        evt = step.get("event") or {}
        if (
            final
            and evt.get("type") == "navigation"
            and (final[-1].get("event") or {}).get("type") == "navigation"
            and (evt.get("url") or evt.get("value")) == ((final[-1].get("event") or {}).get("url") or (final[-1].get("event") or {}).get("value"))
        ):
            continue
        final.append(step)
    return final


def build_fallback_prompt(
    steps: list[dict[str, Any]],
    label: str,
    goal: str,
    start_url: str = "",
) -> str:
    """Deterministic prompt when Ollama is unavailable."""
    url = start_url or infer_start_url(steps) or "https://"
    lines = [
        f"WORKFLOW: {label or 'Untitled'}",
        f"GOAL: {goal or 'Automate the recorded task'}",
        f"START URL: {url}",
        "",
        "STEPS:",
    ]
    for i, step in enumerate(steps):
        evt = step.get("event") or {}
        t = evt.get("type", "unknown").upper()
        if t == "FILL":
            lines.append(f"{i + 1}. Fill \"{evt.get('label', 'field')}\" with \"{evt.get('value', '')}\"")
        elif t == "CLICK":
            lines.append(f"{i + 1}. Click \"{evt.get('label', 'element')}\"")
        elif t == "SCROLL":
            lines.append(f"{i + 1}. Scroll down on the page")
        elif t == "SELECT":
            lines.append(f"{i + 1}. Select \"{evt.get('text') or evt.get('value', '')}\" in \"{evt.get('label', 'dropdown')}\"")
        elif t == "ENTER":
            lines.append(f"{i + 1}. Press Enter in \"{evt.get('label', 'field')}\"")
        else:
            lines.append(f"{i + 1}. {t} — {evt.get('label', '')}")
    return "\n".join(lines)


def format_step_line(step: dict[str, Any], index: int) -> str:
    """Human-readable line for LLM synthesis (no screenshot bytes)."""
    evt = step.get("event") or {}
    t = evt.get("type", "unknown").upper()
    parts = [f"{index + 1}. {t}"]
    url = evt.get("url") or ""
    if url:
        parts.append(f"   URL: {url}")
    if evt.get("label"):
        parts.append(f"   Element: \"{evt['label']}\"")
    if evt.get("type") == "scroll" and evt.get("value"):
        parts.append(f"   Scroll position (px): {evt['value']}")
    elif evt.get("value"):
        parts.append(f"   Value: \"{evt['value']}\"")
    if evt.get("type") == "select" and evt.get("text"):
        parts.append(f"   Option: \"{evt['text']}\"")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Action-first workflow helpers
# ---------------------------------------------------------------------------

def event_from_step(step: dict[str, Any]) -> dict[str, Any]:
    """Return the action/event payload for both legacy and action-first steps."""
    event = step.get("event") if isinstance(step, dict) else None
    if isinstance(event, dict):
        return event
    return step if isinstance(step, dict) else {}


def normalize_action_steps(raw_steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize action-first steps while preserving replay fields."""
    normalized_steps: list[dict[str, Any]] = []
    for step in raw_steps:
        event = dict(event_from_step(step))
        action = event.get("action") or event.get("type") or "unknown"
        event["action"] = action
        event["type"] = action
        if is_noise_event(event):
            continue
        if action == "screenshot":
            continue
        normalized_steps.append({**step, "event": event})

    deduped = _merge_and_trim(normalized_steps)
    actions = [event_from_step(step) for step in deduped]
    meta = {
        "startUrl": infer_start_url(deduped),
        "rawCount": len(raw_steps),
        "cleanedCount": len(deduped),
        "droppedCount": len(raw_steps) - len(deduped),
        "filterMode": "action-first",
        "fallbackScreenshotCount": sum(1 for step in raw_steps if (step.get("screenshot") or "")),
        "selectorFallbackCount": sum(1 for action in actions if action.get("selectorFailed")),
    }
    return deduped, meta


def _variable_name(label: str, fallback: str, used: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (label or fallback or "value").lower()).strip("_")
    if not base:
        base = "value"
    if base[0].isdigit():
        base = f"value_{base}"
    name = base[:32]
    original = name
    i = 2
    while name in used:
        name = f"{original}_{i}"
        i += 1
    used.add(name)
    return name


def infer_action_variables(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Infer reusable variables from user-entered values."""
    variables: list[dict[str, Any]] = []
    used: set[str] = set()
    for step in steps:
        event = event_from_step(step)
        action = event.get("action") or event.get("type")
        if action not in {"fill", "select"}:
            continue
        value = event.get("value")
        if value is None:
            continue
        value = str(value)
        if not value and not event.get("sensitive"):
            continue
        label = event.get("label") or event.get("text") or ""
        name = _variable_name(label, action, used)
        variables.append({
            "name": name,
            "sourceActionId": event.get("id", ""),
            "defaultValue": "" if event.get("sensitive") else value,
            "sensitive": bool(event.get("sensitive")),
            "selector": event.get("selector", ""),
            "label": label,
        })
    return variables


def _value_for_description(event: dict[str, Any], variables: list[dict[str, Any]]) -> str:
    action_id = event.get("id", "")
    match = next((v for v in variables if v.get("sourceActionId") == action_id), None)
    if match:
        return "{{" + match["name"] + "}}"
    return str(event.get("value") or "")


def build_workflow_description(
    steps: list[dict[str, Any]],
    label: str = "",
    goal: str = "",
    start_url: str = "",
    variables: list[dict[str, Any]] | None = None,
) -> str:
    """Build compact reusable workflow text from structured actions."""
    variables = variables if variables is not None else infer_action_variables(steps)
    url = start_url or infer_start_url(steps) or "https://"
    lines = [
        f"WORKFLOW: {label or 'Untitled'}",
        f"GOAL: {goal or 'Automate the recorded browser task'}",
        f"START URL: {url}",
        "",
        "ACTIONS:",
    ]

    action_index = 1
    for step in steps:
        event = event_from_step(step)
        action = event.get("action") or event.get("type") or "unknown"
        selector = event.get("selector") or "(no selector)"
        target = event.get("label") or event.get("text") or event.get("tag") or "element"

        if action == "navigation":
            value = event.get("value") or event.get("url") or ""
            if value and value != url:
                lines.append(f"{action_index}. Navigate to {value}.")
                action_index += 1
        elif action == "fill":
            lines.append(f"{action_index}. Fill {target} with {_value_for_description(event, variables)} using {selector}.")
            action_index += 1
        elif action == "select":
            value = _value_for_description(event, variables)
            option = event.get("text") or value
            lines.append(f"{action_index}. Select {option} in {target} using {selector}.")
            action_index += 1
        elif action == "check":
            state = "checked" if event.get("checked") else "unchecked"
            lines.append(f"{action_index}. Set checkbox {target} to {state} using {selector}.")
            action_index += 1
        elif action == "radio":
            lines.append(f"{action_index}. Choose radio option {target} using {selector}.")
            action_index += 1
        elif action == "submit":
            lines.append(f"{action_index}. Submit form {target} using {selector}.")
            action_index += 1
        elif action == "enter":
            lines.append(f"{action_index}. Press Enter in {target} using {selector}.")
            action_index += 1
        elif action == "click":
            lines.append(f"{action_index}. Click {target} using {selector}.")
            action_index += 1

    if action_index == 1:
        lines.append("1. No specific browser actions were recorded.")

    return "\n".join(lines)


def build_llm_workflow_prompt(
    steps: list[dict[str, Any]],
    label: str = "",
    goal: str = "",
    start_url: str = "",
) -> str:
    """Prepare a compact text-only prompt for optional workflow synthesis."""
    compact_actions = []
    for step in steps:
        event = event_from_step(step)
        compact_actions.append({
            "timestamp": event.get("timestamp"),
            "url": event.get("url"),
            "action": event.get("action") or event.get("type"),
            "selector": event.get("selector"),
            "selectorType": event.get("selectorType"),
            "selectorAlternates": event.get("selectorAlternates") or [],
            "text": event.get("text") or event.get("label") or "",
            "value": "" if event.get("sensitive") else event.get("value", ""),
            "checked": event.get("checked"),
        })

    return (
        "Convert the following browser actions into a reusable automation workflow. "
        "Replace user-entered values with variables where appropriate. "
        "Keep selectors and page URLs. Do not invent steps.\n\n"
        f"Workflow name: {label or 'Untitled'}\n"
        f"Goal: {goal or 'Automate the recorded task'}\n"
        f"Start URL: {start_url or infer_start_url(steps) or ''}\n\n"
        f"Actions JSON:\n{json.dumps(compact_actions, ensure_ascii=False)}"
    )
