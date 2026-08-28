"use client";
import { useEffect, useRef, useState } from "react";

type Run = {
  run_id: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "success" | "error";
  result: { answer: string; iterations: number; screenshots: unknown[] } | null;
  error: string | null;
};

type Task = {
  id: string;
  label: string;
  prompt: string;
  schedule_type: "once" | "daily" | "cron";
  run_at: string | null;
  cron_expr: string | null;
  timezone: string;
  status: "scheduled" | "running" | "idle" | "error";
  created_at: string;
  next_run: string | null;
  last_run: string | null;
  runs: Run[];
};

const API = "http://127.0.0.1:8000";
const IST = "Asia/Kolkata";

function formatIST(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Intl.DateTimeFormat("en-IN", {
      timeZone: IST,
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

function formatNextRun(iso: string | null): string {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    const now = new Date();
    const diff = d.getTime() - now.getTime();
    const mins = Math.round(diff / 60000);
    const hrs = Math.round(diff / 3600000);
    const days = Math.round(diff / 86400000);
    if (diff < 0) return "Overdue";
    if (mins < 1) return "In less than a minute";
    if (mins < 60) return `In ${mins} min`;
    if (hrs < 24) return `In ${hrs}h (${new Intl.DateTimeFormat("en-IN", { timeZone: IST, timeStyle: "short" }).format(d)})`;
    return `In ${days}d — ${formatIST(iso)}`;
  } catch {
    return iso;
  }
}

const STATUS_STYLES: Record<string, string> = {
  scheduled: "bg-blue-50 text-blue-700 border-blue-100",
  running: "bg-amber-50 text-amber-700 border-amber-100",
  idle: "bg-gray-50 text-gray-500 border-gray-100",
  error: "bg-red-50 text-red-700 border-red-100",
};

const CRON_EXAMPLES = [
  { label: "Every day at 9 PM", value: "0 21 * * *" },
  { label: "Every Monday 8 AM", value: "0 8 * * 1" },
  { label: "Every hour", value: "0 * * * *" },
];

export default function SchedulerPage() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [runningIds, setRunningIds] = useState<Set<string>>(new Set());
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // Form state
  const [label, setLabel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [scheduleType, setScheduleType] = useState<"once" | "daily" | "cron">("once");
  const [runAt, setRunAt] = useState("");
  const [dailyTime, setDailyTime] = useState("21:00");
  const [cronExpr, setCronExpr] = useState("0 21 * * *");

  async function fetchTasks() {
    try {
      const res = await fetch(`${API}/api/scheduler/tasks`);
      const data = await res.json();
      setTasks(data.tasks ?? []);
    } catch {
      // silently ignore poll errors
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchTasks();
    pollRef.current = setInterval(fetchTasks, 5000);
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  }, []);

  function resetForm() {
    setLabel(""); setPrompt(""); setScheduleType("once");
    setRunAt(""); setDailyTime("21:00"); setCronExpr("0 21 * * *");
    setFormError(null);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!prompt.trim()) { setFormError("Prompt is required."); return; }
    setSubmitting(true);
    setFormError(null);
    try {
      const body: Record<string, string> = {
        prompt: prompt.trim(),
        label: label.trim(),
        schedule_type: scheduleType,
        timezone: IST,
      };
      if (scheduleType === "once") {
        if (!runAt) { setFormError("Please pick a date and time."); setSubmitting(false); return; }
        body.run_at = new Date(runAt).toISOString();
      } else if (scheduleType === "daily") {
        body.run_at = dailyTime;
      } else {
        body.cron_expr = cronExpr;
      }
      const res = await fetch(`${API}/api/scheduler/tasks`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail ?? JSON.stringify(json));
      await fetchTasks();
      resetForm();
      setShowForm(false);
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  }

  async function deleteTask(id: string) {
    await fetch(`${API}/api/scheduler/tasks/${id}`, { method: "DELETE" });
    await fetchTasks();
  }

  async function runNow(id: string) {
    setRunningIds((s) => new Set(s).add(id));
    try {
      await fetch(`${API}/api/scheduler/tasks/${id}/run`, { method: "POST" });
      await fetchTasks();
    } finally {
      setRunningIds((s) => { const n = new Set(s); n.delete(id); return n; });
    }
  }

  const showFormPanel = showForm || (tasks.length === 0 && !loading);

  return (
    <div className="h-screen overflow-y-auto" style={{ background: "var(--bg)" }}>
    <div className="max-w-4xl mx-auto px-6 py-10">
      {/* Header */}
      <div className="flex items-start justify-between mb-8 gap-4 flex-wrap">
        <div>
          <h1 className="text-3xl font-extrabold text-gray-900 mb-1">Task Scheduler</h1>
          <p className="text-gray-500 text-sm max-w-lg">
            Schedule browser-automation tasks to run at any time. Powered by Gemini AI — set it and forget it.
          </p>
        </div>
        {tasks.length > 0 && (
          <button
            onClick={() => { setShowForm((s) => !s); if (showForm) resetForm(); }}
            className="bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors flex-shrink-0"
          >
            {showForm ? "Cancel" : "+ New Task"}
          </button>
        )}
      </div>

      {/* Create Form */}
      {showFormPanel && (
        <div className="border border-indigo-100 rounded-2xl bg-white shadow-sm mb-8 overflow-hidden">
          <div className="px-6 py-4 border-b border-gray-50 bg-indigo-50/40">
            <h2 className="text-sm font-semibold text-indigo-900">Schedule a New Task</h2>
          </div>
          <form onSubmit={handleSubmit} className="p-6 space-y-5">
            {/* Label */}
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">
                Label <span className="text-gray-400 font-normal">(optional)</span>
              </label>
              <input
                type="text"
                placeholder="e.g. Daily GitHub Check"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-300"
              />
            </div>

            {/* Prompt */}
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">
                Prompt <span className="text-red-500">*</span>
              </label>
              <textarea
                rows={3}
                placeholder="e.g. Go to github.com/yourusername and tell me the last commit message and time."
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-300 resize-none"
              />
            </div>

            {/* Schedule type tabs */}
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-2">Schedule</label>
              <div className="flex bg-gray-100 rounded-lg p-1 gap-1 w-fit">
                {(["once", "daily", "cron"] as const).map((t) => (
                  <button
                    key={t}
                    type="button"
                    onClick={() => setScheduleType(t)}
                    className={`px-4 py-1.5 rounded-md text-xs font-medium transition-colors capitalize ${
                      scheduleType === t
                        ? "bg-white text-gray-900 shadow-sm"
                        : "text-gray-500 hover:text-gray-700"
                    }`}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </div>

            {/* Schedule inputs */}
            {scheduleType === "once" && (
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Run at (IST)</label>
                <input
                  type="datetime-local"
                  value={runAt}
                  onChange={(e) => setRunAt(e.target.value)}
                  className="border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-300"
                />
                <p className="text-xs text-gray-400 mt-1">Time is treated as IST (Asia/Kolkata).</p>
              </div>
            )}

            {scheduleType === "daily" && (
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Daily time (IST)</label>
                <div className="flex items-center gap-3">
                  <input
                    type="time"
                    value={dailyTime}
                    onChange={(e) => setDailyTime(e.target.value)}
                    className="border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-300"
                  />
                  <span className="text-xs text-gray-400">Asia/Kolkata (IST)</span>
                </div>
              </div>
            )}

            {scheduleType === "cron" && (
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Cron expression</label>
                <input
                  type="text"
                  value={cronExpr}
                  onChange={(e) => setCronExpr(e.target.value)}
                  placeholder="0 21 * * *"
                  className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-300"
                />
                <div className="flex flex-wrap gap-2 mt-2">
                  {CRON_EXAMPLES.map((ex) => (
                    <button
                      key={ex.value}
                      type="button"
                      onClick={() => setCronExpr(ex.value)}
                      className="text-xs px-2 py-1 bg-gray-100 hover:bg-indigo-50 hover:text-indigo-700 text-gray-600 rounded transition-colors"
                    >
                      {ex.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {formError && (
              <div className="p-3 bg-red-50 border border-red-100 rounded-lg text-red-600 text-xs">
                {formError}
              </div>
            )}

            <div className="flex items-center gap-3 pt-1">
              <button
                type="submit"
                disabled={submitting}
                className="bg-indigo-600 hover:bg-indigo-700 disabled:bg-indigo-300 text-white text-sm font-medium px-5 py-2.5 rounded-lg transition-colors"
              >
                {submitting ? "Scheduling…" : "Schedule Task"}
              </button>
              {showForm && (
                <button
                  type="button"
                  onClick={() => { setShowForm(false); resetForm(); }}
                  className="text-sm text-gray-400 hover:text-gray-600 transition-colors"
                >
                  Cancel
                </button>
              )}
            </div>
          </form>
        </div>
      )}

      {/* Loading skeleton */}
      {loading && (
        <div className="space-y-4">
          {[1, 2].map((i) => (
            <div key={i} className="h-28 bg-gray-100 rounded-2xl animate-pulse" />
          ))}
        </div>
      )}

      {/* Empty state */}
      {!loading && tasks.length === 0 && !showFormPanel && (
        <div className="text-center py-20 border border-dashed border-gray-200 rounded-2xl">
          <p className="text-4xl mb-3">🕐</p>
          <p className="text-gray-700 font-medium mb-1">No scheduled tasks yet</p>
          <p className="text-gray-400 text-sm">Create a task above to get started.</p>
        </div>
      )}

      {/* Task list */}
      {!loading && tasks.length > 0 && (
        <div className="space-y-4">
          <p className="text-xs text-gray-400 font-medium uppercase tracking-wide">
            {tasks.length} task{tasks.length !== 1 ? "s" : ""}
          </p>
          {tasks.map((task) => (
            <TaskCard
              key={task.id}
              task={task}
              isRunningNow={runningIds.has(task.id)}
              onDelete={() => deleteTask(task.id)}
              onRunNow={() => runNow(task.id)}
            />
          ))}
        </div>
      )}
    </div>
    </div>
  );
}

function TaskCard({
  task,
  isRunningNow,
  onDelete,
  onRunNow,
}: {
  task: Task;
  isRunningNow: boolean;
  onDelete: () => void;
  onRunNow: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const isRunning = task.status === "running" || isRunningNow;

  return (
    <div className="border border-gray-100 rounded-2xl bg-white shadow-sm overflow-hidden">
      <div className="p-5">
        <div className="flex items-start justify-between gap-4 mb-3">
          <div className="flex items-center gap-2.5 flex-wrap">
            <span className="text-sm font-semibold text-gray-900">{task.label || task.prompt.slice(0, 50)}</span>
            <span className={`text-xs px-2 py-0.5 rounded-full border font-medium ${STATUS_STYLES[task.status] ?? STATUS_STYLES.idle}`}>
              {isRunning ? (
                <span className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 bg-amber-500 rounded-full animate-pulse inline-block" />
                  running
                </span>
              ) : task.status}
            </span>
            <span className="text-xs text-gray-400 border border-gray-100 px-2 py-0.5 rounded-full capitalize">
              {task.schedule_type}
            </span>
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            <button
              onClick={onRunNow}
              disabled={isRunning}
              className="text-xs font-medium text-indigo-600 hover:text-indigo-700 border border-indigo-100 hover:border-indigo-300 disabled:opacity-40 px-3 py-1.5 rounded-md transition-colors"
            >
              {isRunning ? "Running…" : "Run Now"}
            </button>
            <button
              onClick={onDelete}
              className="text-xs font-medium text-gray-400 hover:text-red-600 border border-gray-100 hover:border-red-100 px-3 py-1.5 rounded-md transition-colors"
            >
              Delete
            </button>
          </div>
        </div>

        <p className="text-sm text-gray-500 leading-relaxed line-clamp-2 mb-3">{task.prompt}</p>

        <div className="flex items-center gap-5 text-xs text-gray-400 flex-wrap">
          <span>
            <span className="font-medium text-gray-500">Next: </span>
            {task.schedule_type === "once" && !task.next_run ? "Completed" : formatNextRun(task.next_run)}
          </span>
          {task.last_run && (
            <span>
              <span className="font-medium text-gray-500">Last: </span>
              {formatIST(task.last_run)}
            </span>
          )}
          {task.cron_expr && (
            <code className="font-mono bg-gray-50 px-1.5 py-0.5 rounded text-gray-400">{task.cron_expr}</code>
          )}
        </div>
      </div>

      {/* Run history toggle */}
      {task.runs.length > 0 && (
        <div className="border-t border-gray-50">
          <button
            onClick={() => setExpanded((e) => !e)}
            className="w-full px-5 py-2.5 flex items-center justify-between text-xs font-medium text-gray-500 hover:bg-gray-50 transition-colors"
          >
            <span>Run History ({task.runs.length})</span>
            <span className="text-gray-400">{expanded ? "▲" : "▼"}</span>
          </button>
          {expanded && (
            <div className="px-5 pb-4 space-y-2 border-t border-gray-50 pt-3">
              {task.runs.map((run) => (
                <RunRow key={run.run_id} run={run} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function RunRow({ run }: { run: Run }) {
  const [open, setOpen] = useState(false);
  const statusStyle = {
    success: "bg-green-50 text-green-700 border-green-100",
    error: "bg-red-50 text-red-700 border-red-100",
    running: "bg-amber-50 text-amber-700 border-amber-100",
  }[run.status] ?? "bg-gray-50 text-gray-600 border-gray-100";

  return (
    <div className={`border rounded-lg overflow-hidden text-xs ${statusStyle}`}>
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full px-3 py-2 flex items-center gap-3 text-left"
      >
        <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${
          run.status === "success" ? "bg-green-500" :
          run.status === "error" ? "bg-red-500" : "bg-amber-400 animate-pulse"
        }`} />
        <span className="font-medium capitalize">{run.status}</span>
        <span className="text-current opacity-60">{formatIST(run.started_at)}</span>
        {run.result?.iterations && (
          <span className="opacity-50">{run.result.iterations} iterations</span>
        )}
        <span className="ml-auto opacity-50">{open ? "▲" : "▼"}</span>
      </button>
      {open && (
        <div className="px-3 pb-3 border-t border-current border-opacity-10 pt-2">
          {run.result?.answer && (
            <p className="whitespace-pre-wrap opacity-80 leading-relaxed">{run.result.answer}</p>
          )}
          {run.error && (
            <p className="opacity-80">{run.error}</p>
          )}
        </div>
      )}
    </div>
  );
}
