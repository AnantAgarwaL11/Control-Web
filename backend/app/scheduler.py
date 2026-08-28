"""Task scheduler: run agent prompts on a schedule (one-time or recurring)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

TASKS_FILE = Path(__file__).parent.parent / "scheduled_tasks.json"
DEFAULT_TZ = "Asia/Kolkata"
MAX_RUNS_STORED = 20

scheduler = AsyncIOScheduler(timezone=DEFAULT_TZ)

_tasks: dict[str, dict[str, Any]] = {}
_mcp_client: Any = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _load() -> None:
    global _tasks
    if TASKS_FILE.exists():
        try:
            _tasks = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
        except Exception:
            _tasks = {}


def _save() -> None:
    TASKS_FILE.write_text(json.dumps(_tasks, indent=2, default=str), encoding="utf-8")


def _make_trigger(task: dict[str, Any]):
    tz = task.get("timezone", DEFAULT_TZ)
    stype = task["schedule_type"]
    if stype == "once":
        return DateTrigger(run_date=task["run_at"], timezone=tz)
    if stype == "daily":
        h, m = task["run_at"].split(":")
        return CronTrigger(hour=int(h), minute=int(m), timezone=tz)
    # cron
    return CronTrigger.from_crontab(task["cron_expr"], timezone=tz)


def _refresh_next_run(task: dict[str, Any]) -> None:
    job = scheduler.get_job(task["id"])
    if job and job.next_run_time:
        task["next_run"] = job.next_run_time.isoformat()
    elif task["schedule_type"] == "once":
        task["next_run"] = None  # already fired


# ---------------------------------------------------------------------------
# Task execution
# ---------------------------------------------------------------------------

async def _execute_task(task_id: str) -> None:
    from google import genai  # imported here to avoid circular deps at module load
    from app.agent import BrowserAgent
    from app.config import settings

    task = _tasks.get(task_id)
    if not task or not _mcp_client:
        return

    run_id = str(uuid.uuid4())
    started_at = datetime.now().isoformat()
    run: dict[str, Any] = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": None,
        "status": "running",
        "result": None,
        "error": None,
    }
    task.setdefault("runs", []).insert(0, run)
    task["last_run"] = started_at
    task["status"] = "running"
    _save()

    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        agent = BrowserAgent(
            mcp=_mcp_client,
            client=client,
            model=settings.gemini_model,
            max_iterations=settings.max_agent_iterations,
        )
        result = await agent.run(task["prompt"])
        run["status"] = "success"
        # Store answer + screenshots; drop heavy trace to save space
        run["result"] = {
            "answer": result.get("answer"),
            "iterations": result.get("iterations"),
            "screenshots": result.get("screenshots", []),
        }
    except Exception as e:  # noqa: BLE001
        run["status"] = "error"
        run["error"] = str(e)

    run["finished_at"] = datetime.now().isoformat()
    task["status"] = "idle"
    task["runs"] = task["runs"][:MAX_RUNS_STORED]
    _refresh_next_run(task)
    _save()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def set_mcp(mcp: Any) -> None:
    global _mcp_client
    _mcp_client = mcp


def start() -> None:
    _load()
    for task in _tasks.values():
        try:
            trigger = _make_trigger(task)
            scheduler.add_job(
                _execute_task,
                trigger=trigger,
                args=[task["id"]],
                id=task["id"],
                replace_existing=True,
            )
        except Exception:
            task["status"] = "error"
    scheduler.start()


def stop() -> None:
    scheduler.shutdown(wait=False)


def list_tasks() -> list[dict[str, Any]]:
    for task in _tasks.values():
        _refresh_next_run(task)
    return list(_tasks.values())


def get_task(task_id: str) -> dict[str, Any] | None:
    task = _tasks.get(task_id)
    if task:
        _refresh_next_run(task)
    return task


def create_task(
    prompt: str,
    schedule_type: str,
    run_at: str | None = None,
    cron_expr: str | None = None,
    timezone: str = DEFAULT_TZ,
    label: str = "",
) -> dict[str, Any]:
    task_id = str(uuid.uuid4())
    task: dict[str, Any] = {
        "id": task_id,
        "label": label.strip() or prompt[:60],
        "prompt": prompt,
        "schedule_type": schedule_type,
        "run_at": run_at,
        "cron_expr": cron_expr,
        "timezone": timezone,
        "status": "scheduled",
        "created_at": datetime.now().isoformat(),
        "next_run": None,
        "last_run": None,
        "runs": [],
    }
    _tasks[task_id] = task

    trigger = _make_trigger(task)
    scheduler.add_job(
        _execute_task,
        trigger=trigger,
        args=[task_id],
        id=task_id,
        replace_existing=True,
    )
    _refresh_next_run(task)
    _save()
    return task


def delete_task(task_id: str) -> bool:
    if task_id not in _tasks:
        return False
    try:
        scheduler.remove_job(task_id)
    except Exception:
        pass
    del _tasks[task_id]
    _save()
    return True


async def run_task_now(task_id: str) -> bool:
    if task_id not in _tasks:
        return False
    await _execute_task(task_id)
    return True
