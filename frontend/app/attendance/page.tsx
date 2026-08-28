"use client";
import { useCallback, useEffect, useState } from "react";

const API = "http://127.0.0.1:8000";

type Break = { start: string; end?: string };
type AttendanceRecord = {
  date: string;
  checkInTime: string | null;
  checkOutTime: string | null;
  status: string;
  state: "not_checked_in" | "checked_in" | "on_break" | "checked_out";
  totalWorkMins: number | null;
  breaks: Break[];
};

const STATE_LABEL: Record<string, string> = {
  not_checked_in: "Not Checked In",
  checked_in: "Working",
  on_break: "On Break",
  checked_out: "Checked Out",
};

const STATE_COLOR: Record<string, string> = {
  not_checked_in: "#6b7280",
  checked_in: "#16a34a",
  on_break: "#d97706",
  checked_out: "#6b7280",
};

const STATE_DOT: Record<string, string> = {
  not_checked_in: "#9ca3af",
  checked_in: "#4ade80",
  on_break: "#fbbf24",
  checked_out: "#9ca3af",
};

function fmt(iso: string | null): string {
  if (!iso) return "-";
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function fmtMins(mins: number | null): string {
  if (mins === null) return "-";
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

async function readError(res: Response): Promise<string> {
  try {
    const data = await res.json();
    const detail = data.detail;
    if (typeof detail === "string") return detail;
    if (detail?.message) {
      return [
        detail.message,
        detail.status ? `Status: ${detail.status}` : "",
        detail.url ? `URL: ${detail.url}` : "",
        detail.body ? `Body: ${detail.body}` : "",
        detail.error ? `Error: ${detail.error}` : "",
      ].filter(Boolean).join("\n");
    }
    return JSON.stringify(data);
  } catch {
    return await res.text();
  }
}

export default function AttendancePage() {
  const [record, setRecord] = useState<AttendanceRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [acting, setActing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  const fetchToday = useCallback(async () => {
    try {
      const res = await fetch(`${API}/api/bolofy/attendance/today`);
      if (!res.ok) throw new Error(await readError(res));
      const data = await res.json();
      setRecord(data.record ?? null);
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load attendance");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchToday();
  }, [fetchToday]);

  async function act(endpoint: string, successMsg: string) {
    setActing(true);
    setActionMsg(null);
    try {
      const res = await fetch(`${API}${endpoint}`, { method: "POST" });
      if (!res.ok) throw new Error(await readError(res));
      setActionMsg(successMsg);
      await fetchToday();
    } catch (e: unknown) {
      setActionMsg(e instanceof Error ? e.message : "Action failed");
    } finally {
      setActing(false);
    }
  }

  const state = record?.state ?? "not_checked_in";

  return (
    <div className="flex-1 overflow-y-auto" style={{ background: "var(--bg)", minHeight: "100vh" }}>
      <div style={{ maxWidth: 560, margin: "0 auto", padding: "40px 24px" }}>
        <div style={{ marginBottom: 32 }}>
          <h1 className="text-xl font-bold" style={{ fontFamily: "var(--font-syne)", color: "var(--fg)", letterSpacing: "-0.02em" }}>
            Attendance
          </h1>
          <p className="text-sm" style={{ color: "var(--muted)", marginTop: 4 }}>
            {new Date().toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })}
          </p>
        </div>

        {loading && <p className="text-sm" style={{ color: "var(--muted)" }}>Loading...</p>}

        {!loading && error && (
          <div style={{ background: "#fef9c3", border: "1px solid #fde047", borderRadius: 10, padding: "14px 18px", marginBottom: 20 }}>
            <p className="text-sm font-semibold" style={{ color: "#854d0e" }}>Attendance unavailable</p>
            <pre className="text-xs whitespace-pre-wrap" style={{ color: "#713f12", marginTop: 4, fontFamily: "var(--font-dm-sans)" }}>
              {error}
            </pre>
          </div>
        )}

        {!loading && !error && (
          <>
            <div style={{ background: "var(--sidebar)", border: "1px solid var(--border)", borderRadius: 12, padding: 24, marginBottom: 20 }}>
              <div className="flex items-center gap-3 mb-5">
                <div style={{ width: 10, height: 10, borderRadius: "50%", background: STATE_DOT[state], boxShadow: state === "checked_in" ? "0 0 0 3px rgba(74,222,128,0.25)" : undefined }} />
                <span className="text-sm font-semibold" style={{ color: STATE_COLOR[state] }}>
                  {STATE_LABEL[state]}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <Stat label="Check In" value={fmt(record?.checkInTime ?? null)} />
                <Stat label="Check Out" value={fmt(record?.checkOutTime ?? null)} />
                <Stat label="Total Work" value={fmtMins(record?.totalWorkMins ?? null)} />
                <Stat label="Breaks" value={String(record?.breaks?.length ?? 0)} />
              </div>

              {record?.breaks && record.breaks.length > 0 && (
                <div style={{ marginTop: 16, paddingTop: 16, borderTop: "1px solid var(--border)" }}>
                  <p className="text-xs font-semibold uppercase tracking-wider mb-2" style={{ color: "var(--muted)" }}>Break Log</p>
                  {record.breaks.map((b, i) => (
                    <div key={i} className="flex justify-between text-xs" style={{ color: "var(--fg)", marginBottom: 4 }}>
                      <span>Break {i + 1}</span>
                      <span>{fmt(b.start)} - {fmt(b.end ?? null)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {actionMsg && (
              <div style={{ background: actionMsg.includes("success") ? "#f0fdf4" : "#fef9c3", border: `1px solid ${actionMsg.includes("fail") || actionMsg.includes("error") ? "#fde047" : "#86efac"}`, borderRadius: 8, padding: "10px 14px", marginBottom: 16 }}>
                <pre className="text-xs whitespace-pre-wrap" style={{ color: "var(--fg)", fontFamily: "var(--font-dm-sans)" }}>{actionMsg}</pre>
              </div>
            )}

            <div className="flex flex-col gap-3">
              {state === "not_checked_in" && (
                <ActionButton label="Check In" color="#16a34a" disabled={acting} onClick={() => act("/api/bolofy/attendance/checkin", "Checked in successfully")} />
              )}
              {state === "checked_in" && (
                <>
                  <ActionButton label="Start Break" color="#d97706" disabled={acting} onClick={() => act("/api/bolofy/attendance/break/start", "Break started")} />
                  <ActionButton label="Check Out" color="#dc2626" disabled={acting} onClick={() => act("/api/bolofy/attendance/checkout", "Checked out successfully")} />
                </>
              )}
              {state === "on_break" && (
                <ActionButton label="End Break" color="#d97706" disabled={acting} onClick={() => act("/api/bolofy/attendance/break/end", "Break ended")} />
              )}
              {state === "checked_out" && (
                <p className="text-sm text-center" style={{ color: "var(--muted)", padding: "12px 0" }}>
                  You have checked out for today. See you tomorrow!
                </p>
              )}
            </div>

            <button onClick={fetchToday} className="mt-6 text-xs" style={{ color: "var(--muted)", background: "none", border: "none", cursor: "pointer", display: "block", margin: "24px auto 0" }}>
              Refresh
            </button>
          </>
        )}
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs" style={{ color: "var(--muted)", marginBottom: 2 }}>{label}</p>
      <p className="text-sm font-semibold" style={{ color: "var(--fg)" }}>{value}</p>
    </div>
  );
}

function ActionButton({ label, color, disabled, onClick }: {
  label: string;
  color: string;
  disabled: boolean;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className="w-full py-3 rounded-xl text-sm font-semibold transition-opacity"
      style={{ background: color, color: "#fff", opacity: disabled ? 0.6 : 1, cursor: disabled ? "not-allowed" : "pointer", border: "none" }}
    >
      {disabled ? "..." : label}
    </button>
  );
}
