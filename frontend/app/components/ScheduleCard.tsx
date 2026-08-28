type ScheduledTask = {
  id: string;
  label: string;
  prompt: string;
  schedule_type: string;
  run_at: string | null;
  cron_expr: string | null;
  timezone: string;
  next_run: string | null;
};

function formatNextRun(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(iso));
  } catch { return iso; }
}

export default function ScheduleCard({ task }: { task: ScheduledTask }) {
  const scheduleLabel =
    task.schedule_type === "daily" ? `Daily at ${task.run_at} IST` :
    task.schedule_type === "cron" ? `Cron: ${task.cron_expr}` :
    `Once at ${formatNextRun(task.run_at)}`;

  return (
    <div className="mt-2 rounded-xl p-3 max-w-xs"
      style={{ background: "var(--accent-bg)", border: "1px solid var(--accent-border)" }}>
      <p className="text-xs font-semibold uppercase tracking-wider mb-2"
        style={{ color: "var(--accent)", fontSize: 10, letterSpacing: "0.07em" }}>
        ✅ Scheduled Task Created
      </p>
      <p className="text-xs mb-1" style={{ color: "var(--fg)" }}>
        <span className="font-medium">Task:</span> {task.label}
      </p>
      <p className="text-xs mb-1" style={{ color: "var(--fg)" }}>
        <span className="font-medium">Runs:</span> {scheduleLabel}
      </p>
      {task.next_run && (
        <p className="text-xs" style={{ color: "var(--fg)" }}>
          <span className="font-medium">Next:</span> {formatNextRun(task.next_run)}
        </p>
      )}
      <span className="inline-block mt-2 text-xs px-2 py-0.5 rounded-full font-semibold"
        style={{ background: "var(--accent-border)", color: "var(--accent)" }}>
        {scheduleLabel.toUpperCase()}
      </span>
    </div>
  );
}
