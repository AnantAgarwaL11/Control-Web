"""Action-first browser workflow recorder.

The Chrome extension records structured actions and posts them to the backend.
Screenshots are stored only as fallback captures when selector generation or
replay fails.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from app import workflow_storage
from app.step_normalizer import (
    build_llm_workflow_prompt,
    build_workflow_description,
    infer_action_variables,
    normalize_action_steps,
    normalize_steps_light,
)


class TrainingRecorder:
    """Manages one in-memory recording session."""

    def __init__(self) -> None:
        self.recording: bool = False
        self.session_id: str = ""
        self.start_time: datetime | None = None
        self.steps: list[dict[str, Any]] = []
        self._recent_steps: list[dict[str, Any]] = []
        self.fallback_captures: list[dict[str, Any]] = []

    def start(self) -> dict[str, Any]:
        if self.recording:
            return self.status()
        self.recording = True
        self.session_id = str(uuid.uuid4())
        self.start_time = datetime.now(timezone.utc)
        self.steps = []
        self._recent_steps = []
        self.fallback_captures = []
        return self.status()

    def stop(self) -> dict[str, Any]:
        self.recording = False
        return self.status()

    def add_step(self, step: dict[str, Any]) -> None:
        if not self.recording:
            return

        event = dict(step.get("event") or {})
        action = event.get("action") or event.get("type") or "unknown"
        event["action"] = action
        event["type"] = action
        step["event"] = event
        step.setdefault("timestamp", datetime.now(timezone.utc).isoformat())

        screenshot = step.get("screenshot") or event.get("screenshot") or ""
        if screenshot:
            capture = {
                "actionId": event.get("id") or "",
                "reason": event.get("screenshotReason") or step.get("screenshotReason") or "fallback",
                "url": event.get("url") or "",
                "screenshot": screenshot,
                "timestamp": step["timestamp"],
            }
            self.fallback_captures.append(capture)

        self.steps.append(step)

        lightweight = {
            "event": {k: v for k, v in event.items() if k != "screenshot"},
            "timestamp": step.get("timestamp"),
            "hasScreenshot": bool(screenshot),
            "screenshotReason": event.get("screenshotReason") or step.get("screenshotReason") or "",
        }
        self._recent_steps.append(lightweight)
        if len(self._recent_steps) > 25:
            self._recent_steps = self._recent_steps[-25:]

    def status(self) -> dict[str, Any]:
        return {
            "id": self.session_id,
            "recording": self.recording,
            "startedAt": self.start_time.isoformat() if self.start_time else None,
            "stepCount": len(self.steps),
            "actionCount": self.action_count,
            "screenshotCount": len(self.fallback_captures),
            "selectorFallbackCount": self.selector_fallback_count,
            "recentSteps": self._recent_steps,
        }

    @property
    def action_count(self) -> int:
        return sum(1 for step in self.steps if (step.get("event") or {}).get("action") != "screenshot")

    @property
    def selector_fallback_count(self) -> int:
        return sum(1 for step in self.steps if (step.get("event") or {}).get("selectorFailed"))

    def add_checkpoint(self, action_id: str, checkpoint: dict[str, Any]) -> bool:
        """Attach a checkpoint to a step currently in this in-progress recording."""
        for step in self.steps:
            event = step.get("event") or {}
            if event.get("id") == action_id:
                event["checkpoint"] = checkpoint
                step["event"] = event
                return True
        return False

    def get_steps(self) -> list[dict[str, Any]]:
        return self.steps

    def get_cleaned_steps(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        steps, meta = normalize_action_steps(self.steps)
        if not steps and self.steps:
            steps, meta = normalize_steps_light(self.steps)
        return steps, meta

    def build_workflow(self, label: str, goal: str) -> dict[str, Any]:
        steps, meta = self.get_cleaned_steps()
        variables = infer_action_variables(steps)
        start_url = meta.get("startUrl") or ""
        description = build_workflow_description(steps, label, goal, start_url, variables)
        llm_prompt = build_llm_workflow_prompt(steps, label, goal, start_url)
        actions = [dict(step.get("event") or {}, status="untested") for step in steps]
        return {
            "startUrl": start_url,
            "actions": actions,
            "variables": variables,
            "description": description,
            "prompt": description,
            "llmPrompt": llm_prompt,
            "stepCount": len(steps),
            "actionCount": len(actions),
            "rawStepCount": meta.get("rawCount", len(self.steps)),
            "droppedSteps": meta.get("droppedCount", 0),
            "screenshotCount": len(self.fallback_captures),
            "selectorFallbackCount": meta.get("selectorFallbackCount", self.selector_fallback_count),
            "fallbackCaptures": self.fallback_captures,
        }

    def save_workflow(
        self,
        label: str,
        goal: str,
        prompt: str,
        workflow: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        workflow_data = workflow or self.build_workflow(label, goal)
        saved = {
            "id": str(uuid.uuid4()),
            "version": 2,
            "label": label,
            "goal": goal,
            "startUrl": workflow_data.get("startUrl", ""),
            "actions": workflow_data.get("actions", []),
            "variables": workflow_data.get("variables", []),
            "description": workflow_data.get("description", ""),
            "prompt": prompt,
            "llmPrompt": workflow_data.get("llmPrompt", ""),
            "stepCount": workflow_data.get("stepCount", len(workflow_data.get("actions", []))),
            "actionCount": workflow_data.get("actionCount", len(workflow_data.get("actions", []))),
            "screenshotCount": workflow_data.get("screenshotCount", 0),
            "selectorFallbackCount": workflow_data.get("selectorFallbackCount", 0),
            "fallbackCaptures": workflow_data.get("fallbackCaptures", []),
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
        _save_workflow(saved)
        return saved


def list_workflows() -> list[dict[str, Any]]:
    return workflow_storage.load_workflows()


def get_workflow(wf_id: str) -> dict[str, Any] | None:
    return next((w for w in workflow_storage.load_workflows() if w.get("id") == wf_id), None)


def delete_workflow(wf_id: str) -> bool:
    workflows = workflow_storage.load_workflows()
    filtered = [w for w in workflows if w.get("id") != wf_id]
    if len(filtered) == len(workflows):
        return False
    workflow_storage.save_workflows(filtered)
    return True


def update_workflow(wf_id: str, updates: dict[str, Any]) -> bool:
    workflows = workflow_storage.load_workflows()
    for w in workflows:
        if w.get("id") == wf_id:
            w.update(updates)
            workflow_storage.save_workflows(workflows)
            return True
    return False


def _save_workflow(workflow: dict[str, Any]) -> None:
    workflows = workflow_storage.load_workflows()
    workflows.insert(0, workflow)
    workflow_storage.save_workflows(workflows)


def update_action(wf_id: str, action_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    return workflow_storage.update_action(wf_id, action_id, updates)


def delete_action(wf_id: str, action_id: str) -> dict[str, Any] | None:
    return workflow_storage.delete_action(wf_id, action_id)


def move_action(wf_id: str, action_id: str, direction: str) -> dict[str, Any] | None:
    return workflow_storage.move_action(wf_id, action_id, direction)


def set_checkpoint(wf_id: str, action_id: str, checkpoint: dict[str, Any]) -> dict[str, Any] | None:
    return workflow_storage.set_checkpoint(wf_id, action_id, checkpoint)


def remove_checkpoint(wf_id: str, action_id: str) -> dict[str, Any] | None:
    return workflow_storage.remove_checkpoint(wf_id, action_id)
