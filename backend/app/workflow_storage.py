"""Atomic storage for saved workflows, plus per-step health bookkeeping."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

WORKFLOWS_FILE = Path("workflows.json")

_STATUS_KEYS = ("verified", "healed", "failed", "untested")


def load_workflows() -> list[dict[str, Any]]:
    if not WORKFLOWS_FILE.exists():
        return []
    try:
        return json.loads(WORKFLOWS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_workflows(workflows: list[dict[str, Any]]) -> None:
    """Write-temp-then-rename so a crash mid-write can't corrupt the file."""
    tmp = WORKFLOWS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(workflows, indent=2), encoding="utf-8")
    os.replace(tmp, WORKFLOWS_FILE)


def compute_health_summary(actions: list[dict[str, Any]]) -> dict[str, int]:
    summary = {key: 0 for key in _STATUS_KEYS}
    summary["total"] = len(actions)
    for action in actions:
        status = action.get("status", "untested")
        if status not in _STATUS_KEYS:
            status = "untested"
        summary[status] += 1
    return summary


def update_workflow_run_result(
    wf_id: str,
    actions: list[dict[str, Any]],
    last_run_mode: str,
    last_run_at: str,
) -> dict[str, Any] | None:
    workflows = load_workflows()
    for wf in workflows:
        if wf.get("id") == wf_id:
            wf["actions"] = actions
            wf["health"] = compute_health_summary(actions)
            wf["lastRunMode"] = last_run_mode
            wf["lastRunAt"] = last_run_at
            save_workflows(workflows)
            return wf
    return None


def update_action(wf_id: str, action_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    """Edit one action's fields. Resets its status to 'untested' and clears heal history."""
    workflows = load_workflows()
    for wf in workflows:
        if wf.get("id") != wf_id:
            continue
        actions = wf.get("actions") or []
        for action in actions:
            if action.get("id") == action_id:
                action.update(updates)
                action["status"] = "untested"
                action.pop("healInfo", None)
                wf["health"] = compute_health_summary(actions)
                save_workflows(workflows)
                return wf
        return None
    return None


def set_checkpoint(wf_id: str, action_id: str, checkpoint: dict[str, Any]) -> dict[str, Any] | None:
    """Attach (or replace) a checkpoint on one action. Resets its status to 'untested'."""
    workflows = load_workflows()
    for wf in workflows:
        if wf.get("id") != wf_id:
            continue
        actions = wf.get("actions") or []
        for action in actions:
            if action.get("id") == action_id:
                action["checkpoint"] = checkpoint
                action["status"] = "untested"
                save_workflows(workflows)
                return wf
        return None
    return None


def remove_checkpoint(wf_id: str, action_id: str) -> dict[str, Any] | None:
    workflows = load_workflows()
    for wf in workflows:
        if wf.get("id") != wf_id:
            continue
        actions = wf.get("actions") or []
        for action in actions:
            if action.get("id") == action_id:
                action.pop("checkpoint", None)
                save_workflows(workflows)
                return wf
        return None
    return None


def move_action(wf_id: str, action_id: str, direction: str) -> dict[str, Any] | None:
    """Swap an action with its neighbor (direction 'up' or 'down'). No-op at the ends."""
    workflows = load_workflows()
    for wf in workflows:
        if wf.get("id") != wf_id:
            continue
        actions = wf.get("actions") or []
        index = next((i for i, a in enumerate(actions) if a.get("id") == action_id), None)
        if index is None:
            return None
        target = index - 1 if direction == "up" else index + 1
        if 0 <= target < len(actions):
            actions[index], actions[target] = actions[target], actions[index]
            save_workflows(workflows)
        return wf
    return None


def delete_action(wf_id: str, action_id: str) -> dict[str, Any] | None:
    workflows = load_workflows()
    for wf in workflows:
        if wf.get("id") != wf_id:
            continue
        actions = wf.get("actions") or []
        new_actions = [a for a in actions if a.get("id") != action_id]
        if len(new_actions) == len(actions):
            return None
        wf["actions"] = new_actions
        wf["actionCount"] = len(new_actions)
        wf["health"] = compute_health_summary(new_actions)
        save_workflows(workflows)
        return wf
    return None
