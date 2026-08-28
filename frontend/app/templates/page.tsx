"use client";
import { useEffect, useRef, useState } from "react";

const API = "http://127.0.0.1:8000";

type WorkflowAction = {
  id: string;
  action: string;
  label?: string;
  value?: string;
  valueMode?: string;
  sensitive?: boolean;
  metadata?: { inputHint?: string; inputType?: string };
};

type Workflow = {
  id: string;
  label: string;
  actions?: WorkflowAction[];
};

type Template = {
  id: string;
  name: string;
  description: string;
  icon: string;
  workflowLabel: string;
};

type RunProgress = {
  state: "idle" | "running" | "done" | "failed";
  index?: number;
  total?: number;
  description?: string;
};

const TEMPLATES: Template[] = [
  {
    id: "3one4capital-vc",
    name: "3one4capital VC Fill",
    description: "Submit a startup pitch to 3one4 Capital via their Typeform",
    icon: "🏦",
    workflowLabel: "VC",
  },
];

function cleanLabel(label: string, prevLabel?: string): string {
  if (label === "name@example.com") {
    if (prevLabel?.toLowerCase().includes("founder 1") || prevLabel?.toLowerCase().includes("founder1"))
      return "Founder 1 Email";
    if (prevLabel?.toLowerCase().includes("founder 2") || prevLabel?.toLowerCase().includes("founder2"))
      return "Founder 2 Email";
    return "Email";
  }
  if (label === "Type your answer here...") return label;
  return label.replace(/\*$/, "").trim();
}

function getFillActions(workflow: Workflow | null): (WorkflowAction & { displayLabel: string })[] {
  if (!workflow?.actions) return [];
  const fills = workflow.actions.filter((a) => a.action === "fill");
  return fills.map((a, i) => ({
    ...a,
    displayLabel: cleanLabel(a.label ?? "", fills[i - 1]?.label),
  }));
}

export default function TemplatesPage() {
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [selected, setSelected] = useState<Template | null>(null);
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [fillValues, setFillValues] = useState<Record<string, string>>({});
  const [origValues, setOrigValues] = useState<Record<string, string>>({});
  const [mode, setMode] = useState<"ai" | "manual">("manual");
  const [aiFilling, setAiFilling] = useState(false);
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<RunProgress>({ state: "idle" });
  const [result, setResult] = useState<{ ok: boolean; answer: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    fetch(`${API}/api/train/workflows`)
      .then((r) => r.json())
      .then((d) => setWorkflows(d.workflows ?? []))
      .catch(() => {});
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  }, []);

  function openTemplate(tpl: Template) {
    const wf = workflows.find((w) => w.label === tpl.workflowLabel) ?? null;
    setSelected(tpl);
    setWorkflow(wf);
    setResult(null);
    setError(null);
    setProgress({ state: "idle" });
    const vals: Record<string, string> = {};
    getFillActions(wf).forEach((a) => { vals[a.id] = a.value ?? ""; });
    setFillValues(vals);
    setOrigValues(vals);
  }

  async function runAiFill(wf: Workflow | null) {
    const actions = getFillActions(wf);
    if (!actions.length) return;
    setAiFilling(true);
    setError(null);
    try {
      const questions = actions.map((a) => ({
        title: a.displayLabel,
        type: a.metadata?.inputType === "email" ? "email" : "short_answer",
        required: false,
        options: [],
        entry_id: a.id,
      }));
      const res = await fetch(`${API}/api/form/ai-fill`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ questions }),
      });
      if (!res.ok) throw new Error("AI fill failed");
      const data = await res.json();
      const newVals: Record<string, string> = {};
      (data.answers as (string | null)[]).forEach((ans, i) => {
        if (actions[i]) newVals[actions[i].id] = ans ?? "";
      });
      setFillValues(newVals);
    } catch {
      setError("AI fill failed — you can fill manually.");
    } finally {
      setAiFilling(false);
    }
  }

  async function handleRun() {
    if (!workflow) return;
    setSaving(true);
    setError(null);
    setResult(null);
    try {
      const actions = getFillActions(workflow);
      for (const a of actions) {
        const newVal = fillValues[a.id] ?? "";
        if (newVal !== (origValues[a.id] ?? "")) {
          await fetch(`${API}/api/train/workflows/${workflow.id}/actions/${a.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ value: newVal }),
          });
        }
      }
      setSaving(false);
      setRunning(true);
      setProgress({ state: "running", index: 0, total: workflow.actions?.length ?? 0, description: "Starting…" });

      pollRef.current = setInterval(async () => {
        try {
          const pr = await fetch(`${API}/api/train/workflows/${workflow.id}/progress`).then((r) => r.json());
          setProgress(pr);
          if (pr.state === "done" || pr.state === "failed") {
            clearInterval(pollRef.current!);
          }
        } catch { /* ignore */ }
      }, 1000);

      const res = await fetch(`${API}/api/train/workflows/${workflow.id}/run`, { method: "POST" });
      clearInterval(pollRef.current!);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail ?? "Run failed");
      setResult({ ok: data.ok !== false, answer: data.answer || "Workflow completed successfully." });
      setProgress({ state: data.ok !== false ? "done" : "failed" });
    } catch (e: unknown) {
      clearInterval(pollRef.current!);
      const msg = e instanceof Error ? e.message : "An error occurred";
      setError(msg);
      setResult({ ok: false, answer: msg });
      setProgress({ state: "failed" });
    } finally {
      setSaving(false);
      setRunning(false);
    }
  }

  const fillActions = getFillActions(workflow);
  const busy = aiFilling || saving || running;

  if (selected && workflow) {
    return (
      <div style={{ height: "100vh", overflowY: "auto", padding: "32px 40px" }}>
        {/* Header */}
        <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 24 }}>
          <button
            onClick={() => { setSelected(null); setWorkflow(null); setResult(null); setError(null); }}
            style={{ background: "none", border: "none", cursor: "pointer", color: "var(--muted)", fontSize: 20, padding: "2px 6px", borderRadius: 6 }}
            onMouseEnter={e => (e.currentTarget.style.background = "var(--border-2)")}
            onMouseLeave={e => (e.currentTarget.style.background = "none")}
          >←</button>
          <span style={{ fontSize: 20 }}>{TEMPLATES.find(t => t.id === selected.id)?.icon}</span>
          <h1 style={{ fontSize: 18, fontWeight: 600, color: "var(--fg)", margin: 0 }}>{selected.name}</h1>
        </div>

        {/* Mode toggle */}
        <div style={{ display: "flex", gap: 8, marginBottom: 24 }}>
          {(["ai", "manual"] as const).map((m) => (
            <button
              key={m}
              onClick={() => {
                setMode(m);
                if (m === "ai" && !aiFilling) runAiFill(workflow);
              }}
              disabled={busy}
              style={{
                padding: "6px 18px", borderRadius: 20, fontSize: 13, fontWeight: 500, cursor: "pointer",
                border: mode === m ? "none" : "1px solid var(--border)",
                background: mode === m ? "var(--accent)" : "var(--surface)",
                color: mode === m ? "#fff" : "var(--muted)",
                transition: "all 0.15s",
              }}
            >
              {m === "ai" ? "✨ AI Fill" : "✏️ Manual Fill"}
            </button>
          ))}
        </div>

        {/* AI filling state */}
        {aiFilling && (
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 20, padding: "12px 16px", background: "var(--surface)", borderRadius: 10, border: "1px solid var(--border)" }}>
            <span style={{ animation: "spin 1s linear infinite", display: "inline-block" }}>⏳</span>
            <span style={{ fontSize: 13, color: "var(--muted)" }}>AI is filling the fields…</span>
          </div>
        )}

        {/* Fields */}
        <div style={{ display: "flex", flexDirection: "column", gap: 16, marginBottom: 28 }}>
          {fillActions.map((a) => (
            <div key={a.id}>
              <label style={{ display: "block", fontSize: 12, fontWeight: 600, color: "var(--muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: "0.04em" }}>
                {a.displayLabel}
              </label>
              <input
                value={fillValues[a.id] ?? ""}
                onChange={(e) => setFillValues((v) => ({ ...v, [a.id]: e.target.value }))}
                disabled={busy}
                placeholder={a.label === "Type your answer here..." ? "Type your answer here…" : a.displayLabel}
                style={{
                  width: "100%", padding: "10px 14px", borderRadius: 8, fontSize: 14,
                  border: "1px solid var(--border)", background: "var(--surface)",
                  color: "var(--fg)", outline: "none", boxSizing: "border-box",
                  opacity: busy ? 0.6 : 1,
                }}
                onFocus={e => (e.currentTarget.style.borderColor = "var(--accent)")}
                onBlur={e => (e.currentTarget.style.borderColor = "var(--border)")}
              />
            </div>
          ))}
        </div>

        {/* Error */}
        {error && (
          <div style={{ marginBottom: 16, padding: "12px 16px", background: "#fee2e2", border: "1px solid #fca5a5", borderRadius: 8, fontSize: 13, color: "#dc2626" }}>
            {error}
          </div>
        )}

        {/* Progress bar */}
        {running && progress.state === "running" && (
          <div style={{ marginBottom: 16 }}>
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>{progress.description || "Running…"}</span>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>{progress.index ?? 0} / {progress.total ?? 0}</span>
            </div>
            <div style={{ height: 4, background: "var(--border)", borderRadius: 4, overflow: "hidden" }}>
              <div style={{
                height: "100%", borderRadius: 4, background: "var(--accent)",
                width: progress.total ? `${Math.round(((progress.index ?? 0) / progress.total) * 100)}%` : "0%",
                transition: "width 0.3s",
              }} />
            </div>
          </div>
        )}

        {/* Result */}
        {result && (
          <div style={{
            marginBottom: 20, padding: "14px 16px", borderRadius: 10,
            background: result.ok ? "#f0fdf4" : "#fef2f2",
            border: `1px solid ${result.ok ? "#86efac" : "#fca5a5"}`,
            fontSize: 13, color: result.ok ? "#15803d" : "#dc2626",
          }}>
            <div style={{ fontWeight: 600, marginBottom: 4 }}>{result.ok ? "✅ Submitted successfully" : "❌ Run failed"}</div>
            <div style={{ whiteSpace: "pre-wrap", opacity: 0.85 }}>{result.answer}</div>
          </div>
        )}

        {/* Run button */}
        <button
          onClick={handleRun}
          disabled={busy}
          style={{
            padding: "11px 28px", borderRadius: 8, fontSize: 14, fontWeight: 600, cursor: busy ? "not-allowed" : "pointer",
            background: busy ? "var(--border)" : "var(--fg)", color: busy ? "var(--muted)" : "var(--bg)",
            border: "none", transition: "opacity 0.15s",
          }}
        >
          {saving ? "Saving…" : running ? "Running workflow…" : "▶ Run Workflow"}
        </button>

        <style>{`@keyframes spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }`}</style>
      </div>
    );
  }

  if (selected && !workflow) {
    return (
      <div style={{ height: "100vh", display: "flex", alignItems: "center", justifyContent: "center", flexDirection: "column", gap: 12 }}>
        <span style={{ fontSize: 32 }}>⚠️</span>
        <p style={{ color: "var(--muted)", fontSize: 14 }}>Workflow &quot;{selected.workflowLabel}&quot; not found. Make sure it exists in the Train page.</p>
        <button onClick={() => setSelected(null)} style={{ fontSize: 13, color: "var(--accent)", background: "none", border: "none", cursor: "pointer", textDecoration: "underline" }}>
          Back to templates
        </button>
      </div>
    );
  }

  return (
    <div style={{ height: "100vh", overflowY: "auto", padding: "32px 40px" }}>
      <h1 style={{ fontSize: 22, fontWeight: 700, color: "var(--fg)", marginBottom: 6, fontFamily: "var(--font-syne)" }}>
        Predefined Templates
      </h1>
      <p style={{ fontSize: 13, color: "var(--muted)", marginBottom: 32 }}>
        Pre-configured workflows ready to run — edit the fields, then click Run.
      </p>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 16 }}>
        {TEMPLATES.map((tpl) => (
          <button
            key={tpl.id}
            onClick={() => openTemplate(tpl)}
            style={{
              textAlign: "left", padding: "20px", borderRadius: 12, cursor: "pointer",
              background: "var(--surface)", border: "1px solid var(--border)",
              transition: "border-color 0.15s, box-shadow 0.15s",
            }}
            onMouseEnter={e => { (e.currentTarget as HTMLButtonElement).style.borderColor = "var(--accent)"; (e.currentTarget as HTMLButtonElement).style.boxShadow = "0 0 0 3px color-mix(in srgb, var(--accent) 15%, transparent)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLButtonElement).style.borderColor = "var(--border)"; (e.currentTarget as HTMLButtonElement).style.boxShadow = "none"; }}
          >
            <div style={{ fontSize: 32, marginBottom: 12 }}>{tpl.icon}</div>
            <div style={{ fontSize: 15, fontWeight: 600, color: "var(--fg)", marginBottom: 6 }}>{tpl.name}</div>
            <div style={{ fontSize: 12, color: "var(--muted)", lineHeight: 1.5 }}>{tpl.description}</div>
            <div style={{ marginTop: 14, fontSize: 11, color: "var(--accent)", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em" }}>
              Workflow: {tpl.workflowLabel}
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}
