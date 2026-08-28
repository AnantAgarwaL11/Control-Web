"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";

const API = "http://127.0.0.1:8000";

// ── Types ─────────────────────────────────────────────────────────────────────
type RecordingStep = {
  event: {
    type?: string;
    action?: string;
    url?: string;
    label?: string;
    text?: string;
    value?: string;
    selector?: string;
    selectorType?: string;
    selectorAlternates?: string[];
    selectorFailed?: boolean;
    checked?: boolean | null;
    tag?: string;
    screenshotReason?: string;
    selectorConfidence?: "strong" | "weak";
    mergeWithPrevious?: boolean;
  };
  timestamp?: string;
  hasScreenshot?: boolean;
};

type TrainStatus = {
  recording: boolean;
  startedAt?: string;
  stepCount: number;
  actionCount?: number;
  screenshotCount?: number;
  selectorFallbackCount?: number;
  recentSteps: RecordingStep[];
};

type WorkflowAction = {
  id: string;
  action: string;
  selector?: string;
  selectorAlternates?: string[];
  label?: string;
  text?: string;
  value?: string;
  valueMode?: string;
  sensitive?: boolean;
  status?: "verified" | "healed" | "failed" | "untested";
  healInfo?: { previousSelector: string; newSelector: string; healedAt: string };
  checkpoint?: { id: string; region: { xPct: number; yPct: number; wPct: number; hPct: number }; referenceImage: string; timing: string };
};

type WorkflowHealth = { verified: number; healed: number; failed: number; untested: number; total: number };

type Workflow = {
  id: string;
  label: string;
  goal: string;
  prompt: string;
  stepCount: number;
  actionCount?: number;
  screenshotCount?: number;
  selectorFallbackCount?: number;
  variables?: { name: string; defaultValue?: string; sensitive?: boolean }[];
  description?: string;
  createdAt: string;
  actions?: WorkflowAction[];
  health?: WorkflowHealth;
  lastRunMode?: "deterministic" | "healed" | "failed";
  lastRunAt?: string;
};

type PreviewStep = {
  index: number;
  event: RecordingStep["event"];
  action?: RecordingStep["event"];
  timestamp?: string;
  hasScreenshot: boolean;
  screenshot: string;
  screenshotReason?: string;
};

// ── Helpers ───────────────────────────────────────────────────────────────────
async function readError(res: Response): Promise<string> {
  try {
    const d = await res.json();
    const detail = d.detail ?? d;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object" && detail.message) return detail.message;
    return JSON.stringify(detail ?? d);
  } catch {
    return await res.text();
  }
}

async function readErrorDetail(res: Response): Promise<{ message: string; fallbackPrompt?: string }> {
  try {
    const d = await res.json();
    const detail = d.detail ?? d;
    if (typeof detail === "string") return { message: detail };
    if (detail && typeof detail === "object") {
      return {
        message: detail.message || JSON.stringify(detail),
        fallbackPrompt: detail.fallbackPrompt,
      };
    }
    return { message: JSON.stringify(detail ?? d) };
  } catch {
    return { message: await res.text() };
  }
}

function hostOf(url: string) {
  try { return new URL(url).host; } catch { return url || "—"; }
}

function formatDate(iso: string) {
  try {
    return new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
  } catch { return iso; }
}

function healthBadge(health?: WorkflowHealth): { text: string; bg: string; fg: string } | null {
  if (!health || health.total === 0) return null;
  const ok = health.verified + health.healed;
  if (health.failed === 0 && health.untested === 0) {
    return { text: `✓ ${ok}/${health.total} verified`, bg: "#052e16", fg: "#86efac" };
  }
  return { text: `⚠ ${ok}/${health.total} — ${health.total - ok} need attention`, bg: "#2a1c05", fg: "#fbbf24" };
}

function lastRunSummary(wf: Workflow): string | null {
  if (!wf.lastRunAt) return null;
  const when = formatDate(wf.lastRunAt);
  if (wf.lastRunMode === "deterministic") return `Last run: ${when} — deterministic, no AI needed`;
  if (wf.lastRunMode === "healed") return `Last run: ${when} — a step needed AI help, fix saved automatically`;
  if (wf.lastRunMode === "failed") return `Last run: ${when} — a step failed and could not be fixed`;
  return `Last run: ${when}`;
}

function actionStatusIcon(status?: string): string {
  if (status === "verified") return "✓";
  if (status === "healed") return "🔧";
  if (status === "failed") return "⚠";
  return "•";
}

function formatTodayLike(template: string): { value: string; detected: boolean } {
  const today = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  const monthNames = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const y = today.getFullYear();
  const m = pad(today.getMonth() + 1);
  const d = pad(today.getDate());
  const dayNum = today.getDate();
  const monthName = monthNames[today.getMonth()];

  if (/^\d{4}-\d{2}-\d{2}$/.test(template)) return { value: `${y}-${m}-${d}`, detected: true };

  let match = template.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
  if (match) {
    const first = Number(match[1]);
    const second = Number(match[2]);
    const dayFirst = first > 12 || second <= 12;
    return { value: dayFirst ? `${d}/${m}/${y}` : `${m}/${d}/${y}`, detected: true };
  }

  match = template.match(/^(\d{2})-(\d{2})-(\d{4})$/);
  if (match) {
    const first = Number(match[1]);
    const second = Number(match[2]);
    const dayFirst = first > 12 || second <= 12;
    return { value: dayFirst ? `${d}-${m}-${y}` : `${m}-${d}-${y}`, detected: true };
  }

  if (/^\d{1,2} [A-Za-z]+ \d{4}$/.test(template)) return { value: `${dayNum} ${monthName} ${y}`, detected: true };
  if (/^[A-Za-z]+ \d{1,2}, \d{4}$/.test(template)) return { value: `${monthName} ${dayNum}, ${y}`, detected: true };

  return { value: `${y}-${m}-${d}`, detected: false };
}

function describeAction(a: WorkflowAction): string {
  const target = a.label || a.text || a.selector || "element";
  const value = a.sensitive ? "••••••••" : (a.value || "");
  switch (a.action) {
    case "navigation":
      return `Open ${a.value || target}`;
    case "fill":
      return `Fill ${target} with ${value}`;
    case "click":
      return `Click "${target}"`;
    case "select":
      return `Select ${a.value || ""} in ${target}`;
    case "check":
      return `Set checkbox ${target}`;
    case "radio":
      return `Choose radio option ${target}`;
    case "submit":
      return `Submit form ${target}`;
    case "enter":
      return `Press Enter in ${target}`;
    default:
      return `${a.action} ${target}`;
  }
}

function eventIcon(type: string) {
  const icons: Record<string, string> = {
    click: "Click", fill: "Fill", enter: "Enter", select: "Select", navigation: "Nav", scroll: "Scroll",
    check: "Check", radio: "Radio", submit: "Submit", screenshot: "Image",
  };
  return icons[type] ?? type;
}

function stepLabel(step: RecordingStep) {
  const e = step.event;
  const type = e.action || e.type || "unknown";
  if (type === "fill") return `Fill ${e.label || "field"} with "${String(e.value || "").slice(0, 35)}"`;
  if (type === "click") return `Click ${String(e.label || e.text || "element").slice(0, 50)}`;
  if (type === "enter") return `Press Enter on ${e.label || "field"}`;
  if (type === "select") return `Select "${String(e.text || e.value || "").slice(0, 35)}" in ${e.label || "dropdown"}`;
  if (type === "check") return `Set checkbox ${e.label || "field"} ${e.checked ? "checked" : "unchecked"}`;
  if (type === "radio") return `Choose radio ${e.label || e.value || "option"}`;
  if (type === "submit") return `Submit ${e.label || "form"}`;
  if (type === "navigation") return `Navigate to ${hostOf(e.url || "")}`;
  if (type === "scroll") return `Scroll on ${hostOf(e.url || "")}`;
  if (type === "screenshot") return `Fallback screenshot: ${e.screenshotReason || "visual evidence"}`;
  return type;
}

function liveStepIcon(step: RecordingStep): string {
  const evt = step.event;
  if (evt.action === "navigation" && evt.mergeWithPrevious) return "⚠";
  if (evt.selectorConfidence === "weak") return "?";
  return "✓";
}

function liveStepNote(step: RecordingStep): string | null {
  const evt = step.event;
  if (evt.action === "navigation" && evt.mergeWithPrevious) {
    return "Same-page anchor — will be merged with previous step, won't open a new tab";
  }
  if (evt.selectorConfidence === "weak") {
    return "No strong identifier found — using a position-based selector, may be fragile";
  }
  return null;
}

function selectorBadge(step: RecordingStep["event"]) {
  if (step.selectorFailed) return { label: "fallback", color: "#fbbf24", bg: "#422006", border: "#a16207" };
  if (step.selectorType === "xpath") return { label: "xpath", color: "#fdba74", bg: "#431407", border: "#9a3412" };
  if (step.selectorType === "css-path") return { label: "css", color: "#93c5fd", bg: "#0c1a3a", border: "#1d4ed8" };
  if (step.selectorType && step.selectorType !== "none") return { label: step.selectorType, color: "#86efac", bg: "#052e16", border: "#16a34a" };
  return { label: "none", color: "var(--muted)", bg: "var(--bg)", border: "var(--border)" };
}

// ── Page ──────────────────────────────────────────────────────────────────────
type Phase = "idle" | "recording" | "generating" | "review" | "saving";

export default function TrainPage() {
  const router = useRouter();
  const [status, setStatus] = useState<TrainStatus>({ recording: false, stepCount: 0, recentSteps: [] });
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [loading, setLoading] = useState(true);
  const [phase, setPhase] = useState<Phase>("idle");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Stop / review fields
  const [label, setLabel] = useState("");
  const [goal, setGoal] = useState("");
  const [generatedPrompt, setGeneratedPrompt] = useState("");
  const [generatedVariables, setGeneratedVariables] = useState<{ name: string; defaultValue?: string; sensitive?: boolean; label?: string }[]>([]);
  const [generatedActionCount, setGeneratedActionCount] = useState(0);
  const [generatedActions, setGeneratedActions] = useState<WorkflowAction[]>([]);
  const [generatedScreenshotCount, setGeneratedScreenshotCount] = useState(0);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [genInfo, setGenInfo] = useState<string | null>(null);

  // Timer
  const [elapsedSecs, setElapsedSecs] = useState(0);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const stoppingRef = useRef(false);

  const [runningId, setRunningId] = useState<string | null>(null);
  const [runResult, setRunResult] = useState<{ id: string; ok: boolean; answer?: string; summary?: string } | null>(null);
  const [runProgress, setRunProgress] = useState<{ state: string; index: number; total: number; description: string } | null>(null);

  // Action preview
  const [showPreview, setShowPreview] = useState(false);
  const [previewSteps, setPreviewSteps] = useState<PreviewStep[]>([]);
  const [previewIdx, setPreviewIdx] = useState(0);
  const [previewLoading, setPreviewLoading] = useState(false);

  // Workflow editing
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editedPrompt, setEditedPrompt] = useState("");

  // Step editing
  const [editingActionId, setEditingActionId] = useState<string | null>(null);
  const [editedActionValue, setEditedActionValue] = useState("");
  const [editedActionSensitive, setEditedActionSensitive] = useState(false);
  const [editedActionValueMode, setEditedActionValueMode] = useState<"static" | "dynamic_today" | "ai_prompt">("static");
  const [checkpointPreview, setCheckpointPreview] = useState<string | null>(null);

  // Live timer
  useEffect(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    if (!status.recording || !status.startedAt) { setElapsedSecs(0); return; }
    const tick = () => setElapsedSecs(Math.max(0, Math.floor((Date.now() - new Date(status.startedAt!).getTime()) / 1000)));
    tick();
    timerRef.current = setInterval(tick, 1000);
    return () => { if (timerRef.current) clearInterval(timerRef.current); };
  }, [status.recording, status.startedAt]);

  const refreshStatus = useCallback(async () => {
    try {
      const sRes = await fetch(`${API}/api/train/status`);
      if (sRes.ok) {
        const s: TrainStatus = await sRes.json();
        setStatus(s);
        if (s.recording && phase === "idle") setPhase("recording");
        if (!s.recording && phase === "recording" && !stoppingRef.current) {
          setPhase("idle");
        }
      }
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Cannot reach backend");
    } finally {
      setLoading(false);
    }
  }, [phase]);

  const refreshWorkflows = useCallback(async () => {
    try {
      const wRes = await fetch(`${API}/api/train/workflows`);
      if (wRes.ok) {
        const d = await wRes.json();
        setWorkflows(d.workflows ?? []);
      }
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    void refreshWorkflows();
    void refreshStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Poll recording status only while actively recording
  useEffect(() => {
    if (phase !== "recording") return;
    refreshStatus();
    const interval = setInterval(refreshStatus, 4000);
    return () => clearInterval(interval);
  }, [phase, refreshStatus]);

  // ── Actions ──────────────────────────────────────────────────────────────────
  async function startRecording() {
    setBusy(true); setError(null); setSavedMsg(null);
    try {
      const res = await fetch(`${API}/api/train/start`, { method: "POST" });
      if (!res.ok) throw new Error(await readError(res));
      setPhase("recording");
      await refreshStatus();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Could not start recording");
    } finally { setBusy(false); }
  }

  async function stopAndGenerate() {
    if (!label.trim()) { setError("Please enter a workflow name first."); return; }
    setBusy(true); setError(null); setGenInfo(null);
    stoppingRef.current = true;
    try {
      const stopRes = await fetch(`${API}/api/train/stop`, { method: "POST" });
      if (!stopRes.ok) throw new Error(await readError(stopRes));

      setPhase("generating");

      const genRes = await fetch(`${API}/api/train/generate-prompt`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label: label.trim(), goal: goal.trim() }),
      });

      if (!genRes.ok) {
        const err = await readErrorDetail(genRes);
        if (err.fallbackPrompt) {
          setGeneratedPrompt(err.fallbackPrompt);
          setGenInfo("AI could not generate — using rule-based prompt. Review and edit before saving.");
          setPhase("review");
          setError(err.message);
          return;
        }
        throw new Error(err.message);
      }

      const genData = await genRes.json();
      setGeneratedPrompt(genData.prompt ?? "");
      setGeneratedVariables(genData.variables ?? genData.workflow?.variables ?? []);
      setGeneratedActionCount(genData.actionCount ?? genData.stepCount ?? 0);
      setGeneratedActions(genData.actions ?? []);
      setGeneratedScreenshotCount(genData.screenshotCount ?? 0);
      const dropped = genData.droppedSteps ?? 0;
      const start = genData.startUrl || "";
      const parts: string[] = [];
      if (genData.fallback) parts.push(genData.warning || "Using rule-based prompt.");
      if (dropped > 0) parts.push(`Removed ${dropped} noise step(s).`);
      if (start) parts.push(`Start URL: ${start}`);
      if (parts.length) setGenInfo(parts.join(" "));
      if (genData.providerUsed && genData.providerUsed !== "ollama") {
        setGenInfo(prev => (prev ? prev + " " : "") + `(via ${genData.providerUsed})`);
      }
      setPhase("review");
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to generate prompt");
      // Stay recoverable — show review if we have steps, else stopped state
      if (status.stepCount > 0) {
        setPhase("review");
        setGeneratedPrompt("");
        setGeneratedActions([]);
        setGenInfo("Generation failed. Use the action preview, then retry or write the prompt manually.");
      } else {
        setPhase("idle");
      }
    } finally {
      stoppingRef.current = false;
      setBusy(false);
    }
  }

  async function saveWorkflow() {
    if (!label.trim()) { setError("Workflow name is required."); return; }
    if (!generatedPrompt.trim()) { setError("Prompt cannot be empty."); return; }
    setBusy(true); setError(null);
    try {
      const res = await fetch(`${API}/api/train/save`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label: label.trim(), goal: goal.trim(), prompt: generatedPrompt.trim() }),
      });
      if (!res.ok) throw new Error(await readError(res));
      setSavedMsg(`Saved "${label.trim()}" successfully!`);
      setLabel(""); setGoal(""); setGeneratedPrompt("");
      setGeneratedVariables([]); setGeneratedActionCount(0); setGeneratedActions([]); setGeneratedScreenshotCount(0);
      setPhase("idle");
      await refreshStatus();
      await refreshWorkflows();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Could not save workflow");
    } finally { setBusy(false); }
  }

  async function deleteWorkflow(id: string) {
    await fetch(`${API}/api/train/workflows/${id}`, { method: "DELETE" });
    await refreshWorkflows();
  }

  async function updateAction(wfId: string, actionId: string, updates: { value?: string; sensitive?: boolean; valueMode?: string }) {
    if (!actionId) return;
    try {
      const res = await fetch(`${API}/api/train/workflows/${wfId}/actions/${actionId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(updates),
      });
      if (!res.ok) throw new Error(await readError(res));
      const data = await res.json();
      setWorkflows(prev => prev.map(w => (w.id === wfId ? { ...w, ...data.workflow } : w)));
      setEditingActionId(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to update step");
    }
  }

  async function deleteCheckpoint(wfId: string, actionId: string) {
    if (!actionId) return;
    try {
      const res = await fetch(`${API}/api/train/workflows/${wfId}/actions/${actionId}/checkpoint`, { method: "DELETE" });
      if (!res.ok) throw new Error(await readError(res));
      const data = await res.json();
      setWorkflows(prev => prev.map(w => (w.id === wfId ? { ...w, ...data.workflow } : w)));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to delete checkpoint");
    }
  }

  async function deleteAction(wfId: string, actionId: string) {
    if (!actionId) return;
    try {
      const res = await fetch(`${API}/api/train/workflows/${wfId}/actions/${actionId}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed to delete step");
      const data = await res.json();
      setWorkflows(prev => prev.map(w => (w.id === wfId ? { ...w, ...data.workflow } : w)));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to delete step");
    }
  }

  async function moveAction(wfId: string, actionId: string, direction: "up" | "down") {
    if (!actionId) return;
    try {
      const res = await fetch(`${API}/api/train/workflows/${wfId}/actions/${actionId}/move`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ direction }),
      });
      if (!res.ok) throw new Error("Failed to reorder step");
      const data = await res.json();
      setWorkflows(prev => prev.map(w => (w.id === wfId ? { ...w, ...data.workflow } : w)));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to reorder step");
    }
  }

  async function updatePrompt(id: string, newPrompt: string) {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${API}/api/train/workflows/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: newPrompt.trim() }),
      });
      if (!res.ok) throw new Error(await readError(res));
      setEditingId(null);
      setSavedMsg("Prompt updated successfully!");
      await refreshWorkflows();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Could not update prompt");
    } finally {
      setBusy(false);
    }
  }

  async function openPreview() {
    setPreviewLoading(true);
    setShowPreview(true);
    try {
      const res = await fetch(`${API}/api/train/steps`);
      if (!res.ok) throw new Error(await readError(res));
      const data = await res.json();
      const steps: PreviewStep[] = data.steps ?? [];
      setPreviewSteps(steps);
      setPreviewIdx(Math.max(0, steps.length - 1));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Could not load action preview");
      setShowPreview(false);
    } finally {
      setPreviewLoading(false);
    }
  }

  async function runWorkflow(id: string) {
    setRunningId(id); setError(null); setRunResult(null); setRunProgress(null);
    const progressInterval = setInterval(async () => {
      try {
        const res = await fetch(`${API}/api/train/workflows/${id}/progress`);
        if (!res.ok) return;
        const data = await res.json();
        if (data.state && data.state !== "idle") setRunProgress(data);
      } catch { /* progress polling is best-effort */ }
    }, 1000);
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 600_000);
      const res = await fetch(`${API}/api/train/workflows/${id}/run`, {
        method: "POST",
        signal: controller.signal,
      });
      clearTimeout(timeout);
      const data = await res.json();
      if (!res.ok) {
        const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? "Run failed");
        throw new Error(msg);
      }
      const answer = data.answer || (data.ok !== false ? "Workflow completed." : "Workflow failed.");
      const via = data.fallback_from
        ? ` (via ${data.provider_used} — ${data.fallback_from} unavailable)`
        : data.provider_used ? ` (via ${data.provider_used})` : "";
      setRunResult({ id, ok: data.ok !== false, answer: answer + via, summary: data.summary });
      await refreshWorkflows();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Workflow run failed";
      const friendly = msg.includes("429") || msg.toLowerCase().includes("rate limit")
        ? "AI rate limit hit — wait 60 seconds and try again, or set AI_PROVIDER=gemini in backend .env"
        : msg.includes("abort") ? "Workflow run timed out after 10 minutes." : msg;
      setError(friendly);
      setRunResult({ id, ok: false, answer: friendly });
      await refreshWorkflows();
    } finally {
      clearInterval(progressInterval);
      setRunningId(null);
      setRunProgress(null);
    }
  }

  // ── Timer display ─────────────────────────────────────────────────────────
  const mins = Math.floor(elapsedSecs / 60);
  const secs = String(elapsedSecs % 60).padStart(2, "0");
  const timerDisplay = `${mins}:${secs}`;

  // ── Step indicator ────────────────────────────────────────────────────────
  const steps: [string, Phase][] = [
    ["Record", "recording"],
    ["Generate", "generating"],
    ["Review", "review"],
  ];
  const activeIdx = steps.findIndex(([, p]) => p === phase);

  return (
    <div className="h-screen overflow-y-auto" style={{ background: "var(--bg)" }}>
      <div style={{ maxWidth: 880, margin: "0 auto", padding: "36px 28px 80px" }}>

        {/* ── Header ── */}
        <div style={{ marginBottom: 28 }}>
          <h1 style={{ fontSize: 24, fontWeight: 800, fontFamily: "var(--font-syne)", color: "var(--fg)", marginBottom: 4 }}>
            Train
          </h1>
          <p style={{ fontSize: 13, color: "var(--muted)" }}>
          Record structured browser actions in Chrome, then turn them into a reusable automation workflow.
          </p>
        </div>

        {/* ── Progress steps ── */}
        {phase !== "idle" && (
          <div style={{ display: "flex", gap: 0, marginBottom: 24, border: "1px solid var(--border)", borderRadius: 10, overflow: "hidden" }}>
            {steps.map(([name], i) => {
              const isDone = i < activeIdx;
              const isActive = i === activeIdx;
              return (
                <div key={name} style={{
                  flex: 1, padding: "12px 16px", textAlign: "center", fontSize: 12, fontWeight: 600,
                  borderRight: i < steps.length - 1 ? "1px solid var(--border)" : undefined,
                  background: isActive ? "var(--fg)" : isDone ? "#052e16" : "var(--surface)",
                  color: isActive ? "#fff" : isDone ? "#86efac" : "var(--muted)",
                  transition: "background 0.3s",
                }}>
                  <div style={{ fontSize: 10, opacity: 0.7, marginBottom: 2 }}>STEP {i + 1}</div>
                  {isDone ? `✓ ${name}` : name}
                </div>
              );
            })}
          </div>
        )}

        {/* ── Error ── */}
        {error && (
          <div style={{ background: "#450a0a", border: "1px solid #dc2626", color: "#fca5a5", borderRadius: 8, padding: "10px 14px", fontSize: 13, marginBottom: 16 }}>
            {error}
          </div>
        )}

        {/* ── Success ── */}
        {savedMsg && phase === "idle" && (
          <div style={{ background: "#052e16", border: "1px solid #86efac", color: "#86efac", borderRadius: 8, padding: "10px 14px", fontSize: 13, marginBottom: 16 }}>
            ✓ {savedMsg}
          </div>
        )}

        {/* ══ IDLE STATE ══ */}
        {phase === "idle" && (
          <div style={{ background: "var(--surface)", border: "2px dashed var(--border)", borderRadius: 12, padding: "48px 32px", textAlign: "center", marginBottom: 28 }}>
            <div style={{ fontSize: 40, marginBottom: 16 }}>🎬</div>
            <div style={{ fontSize: 17, fontWeight: 700, color: "var(--fg)", marginBottom: 8 }}>Ready to record</div>
            <div style={{ fontSize: 13, color: "var(--muted)", maxWidth: 500, margin: "0 auto 10px" }}>
              Install the <strong style={{ color: "var(--fg)" }}>Web Control Chrome Extension</strong>, then click Start.
              Every click, text entry, dropdown, checkbox, navigation, and form submit will be captured as structured action data.
            </div>
            <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 28, background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: "10px 16px", display: "inline-block" }}>
              💡 Extension folder: <code style={{ color: "var(--fg)" }}>extension/</code> — load via Chrome → Extensions → Developer mode → Load unpacked
            </div>

            {/* Name + goal inputs shown upfront */}
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 20, maxWidth: 540, margin: "0 auto 20px" }}>
              <div style={{ textAlign: "left" }}>
                <label style={{ display: "block", fontSize: 12, fontWeight: 600, color: "var(--fg)", marginBottom: 5 }}>
                  Workflow name <span style={{ color: "#dc2626" }}>*</span>
                </label>
                <input
                  value={label}
                  onChange={e => setLabel(e.target.value)}
                  placeholder="e.g. Apply to LinkedIn jobs"
                  style={{ width: "100%", border: "1px solid var(--border)", borderRadius: 8, padding: "9px 12px", fontSize: 13, outline: "none", background: "var(--bg)", color: "var(--fg)", fontFamily: "inherit" }}
                />
              </div>
              <div style={{ textAlign: "left" }}>
                <label style={{ display: "block", fontSize: 12, fontWeight: 600, color: "var(--fg)", marginBottom: 5 }}>Goal (optional)</label>
                <input
                  value={goal}
                  onChange={e => setGoal(e.target.value)}
                  placeholder="What does this workflow achieve?"
                  style={{ width: "100%", border: "1px solid var(--border)", borderRadius: 8, padding: "9px 12px", fontSize: 13, outline: "none", background: "var(--bg)", color: "var(--fg)", fontFamily: "inherit" }}
                />
              </div>
            </div>

            <button
              onClick={startRecording}
              disabled={busy || !label.trim()}
              style={{
                background: "var(--fg)", color: "var(--bg)", border: "none", borderRadius: 8,
                padding: "12px 36px", fontSize: 14, fontWeight: 700,
                cursor: busy || !label.trim() ? "not-allowed" : "pointer",
                opacity: busy || !label.trim() ? 0.5 : 1,
              }}
            >
              {busy ? "Starting…" : "▶  Start Recording"}
            </button>
          </div>
        )}

        {/* ══ RECORDING STATE ══ */}
        {phase === "recording" && (
          <div style={{ background: "#1a0000", border: "2px solid #dc2626", borderRadius: 12, padding: 24, marginBottom: 24 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 16 }}>
              <RecDot />
              <span style={{ fontWeight: 700, fontSize: 15, color: "#dc2626" }}>Recording</span>
              <span style={{ marginLeft: "auto", fontVariantNumeric: "tabular-nums", fontSize: 13, color: "var(--muted)" }}>
                {timerDisplay}
              </span>
            </div>

            <div style={{ background: "#1c1500", border: "1px solid #713f12", borderRadius: 8, padding: "10px 14px", fontSize: 12, color: "#fde68a", marginBottom: 16 }}>
              💡 After starting, switch to a <strong>new Chrome tab</strong> on your target site (e.g. bolofy.com).
              Actions on localhost / the Train page are ignored. Tab out of each field when done typing (final value is captured).
              Badge shows <strong>REC</strong> while recording.
            </div>

            {/* Live step feed */}
            <div style={{ fontSize: 13, fontWeight: 700, color: "var(--fg)", marginBottom: 8 }}>
              {status.actionCount ?? status.stepCount} action{(status.actionCount ?? status.stepCount) !== 1 ? "s" : ""} recorded
              {(status.screenshotCount ?? 0) > 0 ? ` · ${status.screenshotCount} fallback image${status.screenshotCount !== 1 ? "s" : ""}` : ""}
            </div>
            {status.recentSteps.length > 0 && (
              <div style={{ background: "var(--surface)", borderRadius: 8, maxHeight: 160, overflowY: "auto", marginBottom: 16, border: "1px solid var(--border)" }}>
                {[...status.recentSteps].reverse().map((step, i) => (
                  <div key={i} style={{ display: "flex", flexDirection: "column", gap: 2, padding: "7px 12px", borderBottom: i < status.recentSteps.length - 1 ? "1px solid var(--border)" : undefined }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 11, color: "var(--fg)" }}>
                      <span style={{ flexShrink: 0, width: 16, textAlign: "center" }}>{liveStepIcon(step)}</span>
                      <span style={{ flexShrink: 0, minWidth: 44, color: "var(--muted)", textTransform: "uppercase" }}>
                        {eventIcon(step.event.action || step.event.type || "unknown")}
                      </span>
                      <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{stepLabel(step)}</span>
                      {step.event.url && (
                        <span style={{ color: "var(--muted)", flexShrink: 0, fontSize: 10 }}>{hostOf(step.event.url)}</span>
                      )}
                    </div>
                    {liveStepNote(step) && (
                      <div style={{ fontSize: 10, color: "#fbbf24", paddingLeft: 24 }}>{liveStepNote(step)}</div>
                    )}
                  </div>
                ))}
              </div>
            )}
            {status.recentSteps.length === 0 && (
              <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 16 }}>
                No actions captured yet — switch to Chrome and start your task.
              </div>
            )}

            {status.stepCount > 0 && (
              <button
                type="button"
                onClick={openPreview}
                style={{
                  width: "100%", marginBottom: 12, background: "var(--surface)", color: "var(--fg)",
                  border: "1px solid var(--border)", borderRadius: 8, padding: "10px 16px",
                  fontSize: 13, fontWeight: 600, cursor: "pointer",
                }}
              >
                Preview actions ({status.stepCount})
              </button>
            )}

            <button
              onClick={stopAndGenerate}
              disabled={busy}
              style={{
                width: "100%", background: "#dc2626", color: "#fff", border: "none",
                borderRadius: 8, padding: "12px 24px", fontSize: 14, fontWeight: 700,
                cursor: busy ? "not-allowed" : "pointer", opacity: busy ? 0.6 : 1,
              }}
            >
              {busy ? "Stopping…" : "■  Stop & Generate Prompt"}
            </button>
            <p style={{ textAlign: "center", fontSize: 11, color: "var(--muted)", marginTop: 8 }}>
              The backend will compact {status.stepCount} recorded actions. Screenshots are only used for fallback failures.
            </p>
          </div>
        )}

        {/* ══ GENERATING STATE ══ */}
        {phase === "generating" && (
          <div style={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 12, padding: "48px 32px", textAlign: "center", marginBottom: 24 }}>
            <div style={{ fontSize: 36, marginBottom: 16 }}>🤖</div>
            <div style={{ fontSize: 15, fontWeight: 700, color: "var(--fg)", marginBottom: 8 }}>Generating automation prompt…</div>
            <div style={{ fontSize: 13, color: "var(--muted)", marginBottom: 24 }}>
              Web Control is compacting the recorded actions into a reusable workflow.
              This should be fast because screenshots are not sent to a vision model.
            </div>
            <LoadingDots />
          </div>
        )}

        {/* ══ REVIEW / EDIT PROMPT STATE ══ */}
        {phase === "review" && (
          <div style={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 12, padding: 24, marginBottom: 24 }}>
            {genInfo && (
              <div style={{ background: "#0c1a3a", border: "1px solid #1d4ed8", color: "#93c5fd", borderRadius: 8, padding: "10px 14px", fontSize: 12, marginBottom: 14 }}>
                {genInfo}
              </div>
            )}
            <div style={{ background: "#052e16", border: "1px solid #16a34a", color: "#86efac", borderRadius: 8, padding: "10px 14px", fontSize: 12, marginBottom: 14 }}>
              Prompt is shown below — <strong>not saved yet</strong>. Edit it, then click <strong>Save Workflow</strong> to store it in Saved workflows.
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10, marginBottom: 14 }}>
              <Metric label="Actions" value={String(generatedActionCount || status.stepCount || 0)} />
              <Metric label="Variables" value={String(generatedVariables.length)} />
              <Metric label="Fallback Images" value={String(generatedScreenshotCount)} />
            </div>
            {generatedVariables.length > 0 && (
              <div style={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: "10px 12px", marginBottom: 14 }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: "var(--fg)", marginBottom: 8 }}>Detected variables</div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {generatedVariables.map(variable => (
                    <span key={variable.name} style={{
                      fontSize: 11, color: variable.sensitive ? "#fca5a5" : "#93c5fd",
                      background: variable.sensitive ? "#450a0a" : "#0c1a3a",
                      border: `1px solid ${variable.sensitive ? "#dc2626" : "#1d4ed8"}`,
                      borderRadius: 999, padding: "5px 9px",
                    }}>
                      {`{{${variable.name}}}`}{variable.sensitive ? " · private" : ""}
                    </span>
                  ))}
                </div>
              </div>
            )}
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 16 }}>
              <span style={{ fontSize: 20 }}>✨</span>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 15, fontWeight: 700, color: "var(--fg)" }}>Review Steps</div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>Captured from your recording. You can reorder or delete steps after saving.</div>
              </div>
              <button
                type="button"
                onClick={openPreview}
                style={{
                  background: "var(--bg)", color: "var(--fg)", border: "1px solid var(--border)",
                  borderRadius: 8, padding: "8px 14px", fontSize: 12, fontWeight: 600, cursor: "pointer",
                }}
              >
                Preview
              </button>
            </div>

            <div style={{ marginBottom: 16, display: "flex", flexDirection: "column", gap: 6 }}>
              {generatedActions.length === 0 && (
                <div style={{ fontSize: 12, color: "var(--muted)" }}>No steps captured.</div>
              )}
              {generatedActions.map((action, i) => (
                <div key={action.id || i} style={{
                  display: "flex", alignItems: "center", gap: 10, minWidth: 0, padding: "8px 10px",
                  borderRadius: 6, background: "var(--bg)", border: "1px solid var(--border)",
                }}>
                  <span style={{ fontSize: 12, color: "var(--muted)", width: 24, textAlign: "right", flexShrink: 0 }}>{i + 1}</span>
                  <div style={{ flex: 1, minWidth: 0, fontSize: 13, color: "var(--fg)", overflowWrap: "anywhere", wordBreak: "break-word" }}>
                    {describeAction(action)}
                  </div>
                </div>
              ))}
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 16 }}>
              <div>
                <label style={{ display: "block", fontSize: 12, fontWeight: 600, color: "var(--fg)", marginBottom: 5 }}>Workflow name</label>
                <input value={label} onChange={e => setLabel(e.target.value)}
                  style={{ width: "100%", border: "1px solid var(--border)", borderRadius: 8, padding: "9px 12px", fontSize: 13, outline: "none", background: "var(--bg)", color: "var(--fg)", fontFamily: "inherit" }}
                />
              </div>
              <div>
                <label style={{ display: "block", fontSize: 12, fontWeight: 600, color: "var(--fg)", marginBottom: 5 }}>Goal</label>
                <input value={goal} onChange={e => setGoal(e.target.value)}
                  style={{ width: "100%", border: "1px solid var(--border)", borderRadius: 8, padding: "9px 12px", fontSize: 13, outline: "none", background: "var(--bg)", color: "var(--fg)", fontFamily: "inherit" }}
                />
              </div>
            </div>

            <div style={{ display: "flex", gap: 10 }}>
              <button
                onClick={saveWorkflow}
                disabled={busy}
                style={{
                  flex: 1, background: "var(--fg)", color: "var(--bg)", border: "none",
                  borderRadius: 8, padding: "12px 24px", fontSize: 14, fontWeight: 700,
                  cursor: busy ? "not-allowed" : "pointer", opacity: busy ? 0.6 : 1,
                }}
              >
                {busy ? "Saving…" : "💾  Save Workflow"}
              </button>
              <button
                onClick={() => { setPhase("idle"); setError(null); }}
                style={{ background: "var(--surface)", color: "var(--muted)", border: "1px solid var(--border)", borderRadius: 8, padding: "12px 20px", fontSize: 13, fontWeight: 600, cursor: "pointer" }}
              >
                Discard
              </button>
            </div>
          </div>
        )}

        {/* ══ SAVED WORKFLOWS ══ */}
        <div>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14 }}>
            <h2 style={{ fontSize: 14, fontWeight: 700, color: "var(--fg)" }}>Saved workflows</h2>
            <span style={{ fontSize: 12, color: "var(--muted)" }}>{workflows.length} total</span>
          </div>

          {loading && <p style={{ fontSize: 13, color: "var(--muted)" }}>Loading…</p>}

          {!loading && workflows.length === 0 && (
            <div style={{ textAlign: "center", padding: "40px 20px", border: "2px dashed var(--border)", borderRadius: 10, color: "var(--muted)", fontSize: 13 }}>
              No workflows yet. Record one above.
            </div>
          )}

          {/* Run result — chat-style summary bubble */}
          {runResult && (
            <div style={{
              marginBottom: 12, padding: "12px 16px", borderRadius: 8, fontSize: 13,
              background: runResult.ok ? "#052e16" : "#450a0a",
              border: `1px solid ${runResult.ok ? "#86efac" : "#dc2626"}`,
              color: runResult.ok ? "#86efac" : "#fca5a5",
            }}>
              <div>
                {runResult.ok ? "✓ " : "✗ "}{runResult.answer || (runResult.ok ? "Workflow completed." : "Workflow failed.")}
              </div>
              {runResult.summary && (
                <details style={{ marginTop: 8 }}>
                  <summary style={{ cursor: "pointer", fontSize: 12, opacity: 0.85 }}>View run summary ▾</summary>
                  <pre style={{
                    marginTop: 8, padding: "10px 12px", background: "rgba(0,0,0,0.2)", borderRadius: 6,
                    fontSize: 12, lineHeight: 1.6, whiteSpace: "pre-wrap", wordBreak: "break-word",
                  }}>
                    {runResult.summary}
                  </pre>
                </details>
              )}
            </div>
          )}

          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {workflows.map(wf => (
              <div key={wf.id} style={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 10, padding: "16px 20px" }}>
                <div style={{ display: "flex", alignItems: "flex-start", gap: 14 }}>
                  <div style={{ fontSize: 22, flexShrink: 0, marginTop: 2 }}>📋</div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 14, fontWeight: 700, color: "var(--fg)", marginBottom: 2 }}>{wf.label}</div>
                    {wf.goal && (
                      <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {wf.goal}
                      </div>
                    )}
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>
                      {wf.actionCount ?? wf.stepCount ?? 0} actions · {wf.variables?.length ?? 0} variables · {wf.screenshotCount ?? 0} fallback images · {formatDate(wf.createdAt)}
                    </div>
                    {lastRunSummary(wf) && (
                      <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 2 }}>
                        {lastRunSummary(wf)}
                      </div>
                    )}
                    {runningId === wf.id && runProgress && (
                      <div style={{ marginTop: 8 }}>
                        <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 4 }}>
                          Step {runProgress.index} of {runProgress.total}: {runProgress.description}
                        </div>
                        <div style={{ height: 6, borderRadius: 999, background: "var(--bg)", border: "1px solid var(--border)", overflow: "hidden" }}>
                          <div style={{
                            height: "100%", borderRadius: 999, background: "#16a34a",
                            width: `${runProgress.total ? Math.min(100, (runProgress.index / runProgress.total) * 100) : 0}%`,
                            transition: "width 0.3s ease",
                          }} />
                        </div>
                      </div>
                    )}
                  </div>
                  <div style={{ display: "flex", gap: 8, flexShrink: 0, alignItems: "center" }}>
                    {healthBadge(wf.health) && (
                      <span style={{
                        background: healthBadge(wf.health)!.bg, color: healthBadge(wf.health)!.fg,
                        fontSize: 12, fontWeight: 600, padding: "4px 10px", borderRadius: 999,
                      }}>
                        {healthBadge(wf.health)!.text}
                      </span>
                    )}
                    <button
                      onClick={() => runWorkflow(wf.id)}
                      disabled={runningId === wf.id}
                      title="Runs in Chrome via AI agent — may take 1–3 minutes"
                      style={{ background: "#052e16", color: "#86efac", border: "1px solid #16a34a", borderRadius: 8, padding: "7px 14px", fontSize: 12, fontWeight: 600, cursor: runningId === wf.id ? "not-allowed" : "pointer", opacity: runningId === wf.id ? 0.6 : 1 }}
                    >
                      {runningId === wf.id ? "Running in Chrome…" : "▶ Run"}
                    </button>
                    <button
                      onClick={() => router.push("/scheduler")}
                      style={{ background: "#0c1a3a", color: "#93c5fd", border: "1px solid #1d4ed8", borderRadius: 8, padding: "7px 14px", fontSize: 12, fontWeight: 600, cursor: "pointer" }}
                    >
                      🗓 Schedule
                    </button>
                    <button
                      onClick={() => {
                        setEditingId(editingId === wf.id ? null : wf.id);
                        setEditedPrompt(wf.prompt);
                      }}
                      style={{ background: "var(--surface)", color: editingId === wf.id ? "#93c5fd" : "var(--muted)", border: `1px solid ${editingId === wf.id ? "#1d4ed8" : "var(--border)"}`, borderRadius: 8, padding: "7px 14px", fontSize: 12, fontWeight: 600, cursor: "pointer" }}
                    >
                      {editingId === wf.id ? "✓ Close" : "✏ Edit"}
                    </button>
                    <button
                      onClick={() => deleteWorkflow(wf.id)}
                      style={{ background: "var(--surface)", color: "var(--muted)", border: "1px solid var(--border)", borderRadius: 8, padding: "7px 14px", fontSize: 12, fontWeight: 600, cursor: "pointer" }}
                    >
                      Delete
                    </button>
                  </div>
                </div>

                {/* Edit mode or view mode */}
                {editingId === wf.id ? (
                  <div style={{ marginTop: 16, borderTop: "1px solid var(--border)", paddingTop: 14 }}>
                    <textarea
                      value={editedPrompt}
                      onChange={(e) => setEditedPrompt(e.target.value)}
                      style={{
                        width: "100%", minHeight: 200, padding: "12px", background: "var(--bg)", color: "var(--fg)",
                        border: "1px solid var(--border)", borderRadius: 8, fontSize: 12, fontFamily: "monospace",
                        lineHeight: 1.6, resize: "vertical",
                      }}
                    />
                    <div style={{ display: "flex", gap: 10, marginTop: 12 }}>
                      <button
                        onClick={() => updatePrompt(wf.id, editedPrompt)}
                        disabled={busy}
                        style={{
                          background: "#052e16", color: "#86efac", border: "1px solid #16a34a", borderRadius: 8,
                          padding: "8px 16px", fontSize: 12, fontWeight: 600, cursor: busy ? "not-allowed" : "pointer",
                          opacity: busy ? 0.6 : 1,
                        }}
                      >
                        {busy ? "Saving…" : "💾 Save Changes"}
                      </button>
                      <button
                        onClick={() => setEditingId(null)}
                        style={{
                          background: "var(--bg)", color: "var(--muted)", border: "1px solid var(--border)", borderRadius: 8,
                          padding: "8px 16px", fontSize: 12, fontWeight: 600, cursor: "pointer",
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  /* View mode */
                  (wf.actions && wf.actions.length > 0) ? (
                    <div style={{ marginTop: 12, borderTop: "1px solid var(--border)", paddingTop: 10 }}>
                      <details>
                        <summary style={{
                          fontSize: 11, fontWeight: 700, color: "var(--muted)", marginBottom: 8,
                          display: "flex", justifyContent: "space-between", cursor: "pointer", listStyle: "none",
                        }}>
                          <span>STEPS ({wf.actions.length}) ▾</span>
                        </summary>
                        <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 8 }}>
                          <details>
                            <summary style={{ cursor: "pointer", fontWeight: 400, fontSize: 11, color: "var(--muted)" }}>View raw prompt ▾</summary>
                            <pre style={{
                              marginTop: 8, padding: "10px 12px", background: "var(--bg)", borderRadius: 6,
                              fontSize: 11, lineHeight: 1.6, color: "var(--fg)", overflowX: "auto",
                              whiteSpace: "pre-wrap", wordBreak: "break-word", border: "1px solid var(--border)",
                            }}>
                              {wf.prompt}
                            </pre>
                          </details>
                        </div>
                      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                        {wf.actions.map((action, i) => (
                          <div key={action.id || i} style={{
                            display: "flex", flexDirection: "column", gap: 6, padding: "8px 10px", borderRadius: 6,
                            background: action.status === "healed" ? "#2a1c05" : action.status === "failed" ? "#3a0a0a" : "var(--bg)",
                            border: action.status === "healed" ? "1px solid #92400e" : action.status === "failed" ? "1px solid #991b1b" : "1px solid var(--border)",
                          }}>
                            <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                              <span style={{ fontSize: 14 }}>{actionStatusIcon(action.status)}</span>
                              <span style={{ fontSize: 12, color: "var(--muted)", width: 24, textAlign: "right", flexShrink: 0 }}>{i + 1}</span>
                              <div style={{ flex: 1, minWidth: 0, fontSize: 13, color: "var(--fg)", overflowWrap: "anywhere", wordBreak: "break-word" }}>
                                {describeAction(action)}
                                {action.sensitive && (
                                  <span style={{ fontSize: 10, color: "#fca5a5", marginLeft: 6 }}>· private</span>
                                )}
                                {action.valueMode === "dynamic_today" && (
                                  <span style={{ fontSize: 10, color: "#93c5fd", marginLeft: 6 }}>🔄 today's date</span>
                                )}
                                {action.valueMode === "ai_prompt" && (
                                  <span style={{ fontSize: 10, color: "#93c5fd", marginLeft: 6 }}>🤖 AI prompt</span>
                                )}
                                {action.status === "healed" && action.healInfo && (
                                  <div style={{ fontSize: 11, color: "#fbbf24", marginTop: 2 }}>
                                    AI fixed this step last run — updated from <code>{action.healInfo.previousSelector}</code> to <code>{action.healInfo.newSelector}</code>
                                  </div>
                                )}
                              </div>
                              <span style={{ fontSize: 11, color: "var(--muted)", fontFamily: "monospace", maxWidth: 180, overflow: "hidden", textOverflow: "ellipsis" }}>
                                {action.selector}
                              </span>
                              {action.checkpoint && (
                                <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                                  {action.checkpoint.referenceImage ? (
                                    <>
                                      <img
                                        src={`data:image/png;base64,${action.checkpoint.referenceImage}`}
                                        onClick={() => setCheckpointPreview(action.checkpoint!.referenceImage)}
                                        onError={(e) => {
                                          const img = e.target as HTMLImageElement;
                                          img.style.display = "none";
                                          const fallback = img.nextElementSibling as HTMLElement | null;
                                          if (fallback) fallback.style.display = "inline";
                                        }}
                                        title="Checkpoint — click to preview"
                                        style={{ height: 24, borderRadius: 4, border: "1px solid var(--border)", cursor: "pointer" }}
                                      />
                                      <span style={{ display: "none", fontSize: 11, color: "#fca5a5" }} title="Checkpoint image is corrupt">📷 broken</span>
                                    </>
                                  ) : (
                                    <span title="Checkpoint image is missing" style={{ fontSize: 11, color: "#fca5a5" }}>📷 broken</span>
                                  )}
                                  <button
                                    onClick={() => deleteCheckpoint(wf.id, action.id)}
                                    title="Remove checkpoint"
                                    style={{ background: "none", border: "none", color: "var(--muted)", cursor: "pointer", fontSize: 12 }}
                                  >
                                    🗑
                                  </button>
                                </div>
                              )}
                              {(action.action === "fill" || action.action === "select") && (
                                <button
                                  onClick={() => {
                                    if (editingActionId === action.id) {
                                      setEditingActionId(null);
                                    } else {
                                      setEditingActionId(action.id);
                                      setEditedActionValue(action.value || "");
                                      setEditedActionSensitive(Boolean(action.sensitive));
                                      setEditedActionValueMode(
                                        action.valueMode === "ai_prompt"
                                          ? "ai_prompt"
                                          : action.valueMode === "dynamic_today"
                                          ? "dynamic_today"
                                          : "static",
                                      );
                                    }
                                  }}
                                  title="Edit this step"
                                  style={{ background: "none", border: "none", color: "var(--muted)", cursor: "pointer", fontSize: 12 }}
                                >
                                  ✏️
                                </button>
                              )}
                              <button
                                onClick={() => moveAction(wf.id, action.id, "up")}
                                disabled={i === 0}
                                title="Move step up"
                                style={{ background: "none", border: "none", color: "var(--muted)", cursor: i === 0 ? "default" : "pointer", fontSize: 12, opacity: i === 0 ? 0.3 : 1 }}
                              >
                                ▲
                              </button>
                              <button
                                onClick={() => moveAction(wf.id, action.id, "down")}
                                disabled={i === (wf.actions?.length ?? 0) - 1}
                                title="Move step down"
                                style={{ background: "none", border: "none", color: "var(--muted)", cursor: i === (wf.actions?.length ?? 0) - 1 ? "default" : "pointer", fontSize: 12, opacity: i === (wf.actions?.length ?? 0) - 1 ? 0.3 : 1 }}
                              >
                                ▼
                              </button>
                              <button
                                onClick={() => deleteAction(wf.id, action.id)}
                                title="Delete this step"
                                style={{ background: "none", border: "none", color: "var(--muted)", cursor: "pointer", fontSize: 12 }}
                              >
                                🗑
                              </button>
                            </div>
                            {editingActionId === action.id && (
                              <div style={{ display: "flex", flexDirection: "column", gap: 6, paddingLeft: 34 }}>
                                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                  <input
                                    type={editedActionSensitive ? "password" : "text"}
                                    value={editedActionValue}
                                    onChange={(e) => setEditedActionValue(e.target.value)}
                                    placeholder={editedActionValueMode === "ai_prompt" ? `Describe what to fill in, e.g. "make up a 6-digit reference number"` : "Value"}
                                    style={{
                                      flex: 1, fontSize: 12, padding: "4px 8px", borderRadius: 4,
                                      border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)",
                                    }}
                                  />
                                  {editedActionValueMode !== "ai_prompt" && (
                                    <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11, color: "var(--muted)", whiteSpace: "nowrap" }}>
                                      <input
                                        type="checkbox"
                                        checked={editedActionSensitive}
                                        onChange={(e) => setEditedActionSensitive(e.target.checked)}
                                      />
                                      Make confidential
                                    </label>
                                  )}
                                  <select
                                    value={editedActionValueMode}
                                    onChange={(e) => {
                                      const nextMode = e.target.value as "static" | "dynamic_today" | "ai_prompt";
                                      if (nextMode === "ai_prompt" || editedActionValueMode === "ai_prompt") {
                                        setEditedActionValue("");
                                      }
                                      setEditedActionValueMode(nextMode);
                                    }}
                                    style={{
                                      fontSize: 11, padding: "4px 6px", borderRadius: 4,
                                      border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)",
                                    }}
                                  >
                                    <option value="static">Static value</option>
                                    <option value="dynamic_today">🔄 Today's date</option>
                                    <option value="ai_prompt">🤖 AI prompt</option>
                                  </select>
                                  <button
                                    onClick={() => updateAction(wf.id, action.id, {
                                      value: editedActionValue,
                                      sensitive: editedActionValueMode === "ai_prompt" ? false : editedActionSensitive,
                                      valueMode: editedActionValueMode,
                                    })}
                                    style={{
                                      fontSize: 12, padding: "4px 10px", borderRadius: 4, border: "none",
                                      background: "var(--accent)", color: "#fff", cursor: "pointer",
                                    }}
                                  >
                                    Save
                                  </button>
                                  <button
                                    onClick={() => setEditingActionId(null)}
                                    style={{
                                      fontSize: 12, padding: "4px 10px", borderRadius: 4,
                                      border: "1px solid var(--border)", background: "none", color: "var(--fg)", cursor: "pointer",
                                    }}
                                  >
                                    Cancel
                                  </button>
                                </div>
                                {editedActionValueMode === "dynamic_today" && (() => {
                                  const preview = formatTodayLike(editedActionValue);
                                  return (
                                    <div style={{ fontSize: 11, color: preview.detected ? "var(--muted)" : "#fbbf24" }}>
                                      {preview.detected
                                        ? <>Today would be written as: <strong>{preview.value}</strong></>
                                        : <>Could not detect the date format from "{editedActionValue}" — will fall back to <strong>{preview.value}</strong> (YYYY-MM-DD) at replay time.</>}
                                    </div>
                                  );
                                })()}
                                {editedActionValueMode === "ai_prompt" && (
                                  <div style={{ fontSize: 11, color: "var(--muted)" }}>
                                    This step calls an AI model each time the workflow runs.
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                      </details>
                    </div>
                  ) : wf.prompt ? (
                    <details style={{ marginTop: 10 }}>
                      <summary style={{ fontSize: 11, color: "var(--muted)", cursor: "pointer", userSelect: "none" }}>
                        View automation prompt ▾
                      </summary>
                      <pre style={{
                        marginTop: 8, padding: "10px 12px", background: "var(--bg)", borderRadius: 6,
                        fontSize: 11, lineHeight: 1.6, color: "var(--fg)", overflowX: "auto",
                        whiteSpace: "pre-wrap", wordBreak: "break-word", border: "1px solid var(--border)",
                      }}>
                        {wf.prompt}
                      </pre>
                    </details>
                  ) : null
                )}
              </div>
            ))}
          </div>
        </div>
      </div>

      {showPreview && (
        <CapturePreviewModal
          steps={previewSteps}
          selectedIdx={previewIdx}
          loading={previewLoading}
          onSelect={setPreviewIdx}
          onClose={() => setShowPreview(false)}
          stepLabel={stepLabel}
          eventIcon={eventIcon}
          hostOf={hostOf}
        />
      )}

      {checkpointPreview && (
        <div
          onClick={() => setCheckpointPreview(null)}
          style={{
            position: "fixed", top: 0, left: 0, width: "100vw", height: "100vh",
            background: "rgba(0,0,0,0.7)", display: "flex", alignItems: "center", justifyContent: "center",
            zIndex: 1000, cursor: "pointer",
          }}
        >
          <img
            src={`data:image/png;base64,${checkpointPreview}`}
            style={{ maxWidth: "80vw", maxHeight: "80vh", borderRadius: 8, border: "1px solid var(--border)" }}
          />
        </div>
      )}
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────────────────────
function RecDot() {
  return (
    <>
      <style>{`
        @keyframes recPulse {
          0%, 100% { box-shadow: 0 0 0 4px rgba(220,38,38,0.2); }
          50%       { box-shadow: 0 0 0 8px rgba(220,38,38,0.04); }
        }
      `}</style>
      <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: "50%", background: "#dc2626", flexShrink: 0, animation: "recPulse 1.5s infinite" }} />
    </>
  );
}

function LoadingDots() {
  return (
    <>
      <style>{`
        @keyframes dotBounce {
          0%, 80%, 100% { transform: scale(0.8); opacity: 0.4; }
          40% { transform: scale(1.2); opacity: 1; }
        }
        .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--fg); display: inline-block; margin: 0 4px; animation: dotBounce 1.4s infinite ease-in-out; }
        .dot:nth-child(2) { animation-delay: 0.2s; }
        .dot:nth-child(3) { animation-delay: 0.4s; }
      `}</style>
      <div style={{ textAlign: "center" }}>
        <span className="dot" />
        <span className="dot" />
        <span className="dot" />
      </div>
    </>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ border: "1px solid var(--border)", borderRadius: 6, padding: "8px 10px", background: "var(--bg)", minWidth: 0 }}>
      <div style={{ fontSize: 10, color: "var(--muted)", fontWeight: 700, textTransform: "uppercase", marginBottom: 4 }}>
        {label}
      </div>
      <div style={{ fontSize: 12, color: "var(--fg)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
        {value || "-"}
      </div>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: "10px 12px" }}>
      <div style={{ fontSize: 10, color: "var(--muted)", fontWeight: 700, textTransform: "uppercase", marginBottom: 4 }}>
        {label}
      </div>
      <div style={{ fontSize: 16, color: "var(--fg)", fontWeight: 800 }}>
        {value}
      </div>
    </div>
  );
}

type CapturePreviewModalProps = {
  steps: PreviewStep[];
  selectedIdx: number;
  loading: boolean;
  onSelect: (idx: number) => void;
  onClose: () => void;
  stepLabel: (step: RecordingStep) => string;
  eventIcon: (type: string) => string;
  hostOf: (url: string) => string;
};

function CapturePreviewModal({
  steps, selectedIdx, loading, onSelect, onClose, stepLabel, eventIcon, hostOf,
}: CapturePreviewModalProps) {
  const current = steps[selectedIdx];
  const b64 = current?.screenshot?.startsWith("data:")
    ? current.screenshot.split(",")[1]
    : current?.screenshot;

  return (
    <div
      role="dialog"
      aria-modal="true"
      style={{
        position: "fixed", inset: 0, zIndex: 1000, background: "rgba(0,0,0,0.65)",
        display: "flex", alignItems: "center", justifyContent: "center", padding: 24,
      }}
      onClick={onClose}
    >
      <div
        onClick={e => e.stopPropagation()}
        style={{
          width: "min(960px, 100%)", maxHeight: "90vh", background: "var(--surface)",
          borderRadius: 12, border: "1px solid var(--border)", display: "flex",
          flexDirection: "column", overflow: "hidden",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", padding: "14px 18px", borderBottom: "1px solid var(--border)" }}>
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: 15, fontWeight: 700, color: "var(--fg)" }}>Action preview</div>
            <div style={{ fontSize: 11, color: "var(--muted)" }}>
              Every recorded browser action, with selector details and optional fallback screenshots.
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            style={{ background: "none", border: "none", fontSize: 20, cursor: "pointer", color: "var(--muted)", lineHeight: 1 }}
          >
            ×
          </button>
        </div>

        {loading ? (
          <div style={{ padding: 48, textAlign: "center", color: "var(--muted)" }}>Loading actions...</div>
        ) : steps.length === 0 ? (
          <div style={{ padding: 48, textAlign: "center", color: "var(--muted)" }}>No actions available.</div>
        ) : (
          <div style={{ display: "flex", flex: 1, minHeight: 0 }}>
            <div style={{ width: 280, borderRight: "1px solid var(--border)", overflowY: "auto", flexShrink: 0 }}>
              {steps.map((step, i) => (
                <button
                  key={i}
                  type="button"
                  onClick={() => onSelect(i)}
                  style={{
                    display: "flex", gap: 8, alignItems: "center", width: "100%", textAlign: "left",
                    padding: "10px 12px", border: "none", borderBottom: "1px solid var(--border)",
                    background: i === selectedIdx ? "var(--bg)" : "transparent",
                    cursor: "pointer", fontSize: 11, color: "var(--fg)",
                  }}
                >
                  <span style={{ width: 48, fontSize: 10, color: "var(--muted)", textTransform: "uppercase" }}>
                    {eventIcon(step.event.action || step.event.type || "unknown")}
                  </span>
                  <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {stepLabel({ event: step.event })}
                  </span>
                  {step.hasScreenshot && <span style={{ color: "#fbbf24", fontSize: 9 }}>img</span>}
                </button>
              ))}
            </div>
            <div style={{ flex: 1, padding: 16, overflowY: "auto", display: "flex", flexDirection: "column", gap: 12 }}>
              {current && (
                <>
                  <div style={{ fontSize: 12, color: "var(--fg)", fontWeight: 600 }}>
                    Step {current.index + 1} · {current.event.action || current.event.type}
                    {current.event.url && (
                      <span style={{ fontWeight: 400, color: "var(--muted)", marginLeft: 8 }}>
                        {hostOf(current.event.url)}
                      </span>
                    )}
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                    <Detail label="Action" value={current.event.action || current.event.type || ""} />
                    <Detail label="Selector type" value={current.event.selectorType || "none"} />
                    <Detail label="Label/Text" value={current.event.label || current.event.text || ""} />
                    <Detail label="Value" value={current.event.value || (typeof current.event.checked === "boolean" ? String(current.event.checked) : "")} />
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    {(() => {
                      const badge = selectorBadge(current.event);
                      return (
                        <span style={{
                          fontSize: 10, fontWeight: 700, color: badge.color, background: badge.bg,
                          border: `1px solid ${badge.border}`, borderRadius: 999, padding: "4px 8px",
                          textTransform: "uppercase",
                        }}>
                          {badge.label}
                        </span>
                      );
                    })()}
                    <code style={{
                      flex: 1, minWidth: 0, color: "var(--fg)", background: "var(--bg)",
                      border: "1px solid var(--border)", borderRadius: 6, padding: "8px",
                      fontSize: 11, overflowX: "auto", whiteSpace: "nowrap",
                    }}>
                      {current.event.selector || "(no selector)"}
                    </code>
                  </div>
                  {!!current.event.selectorAlternates?.length && (
                    <div>
                      <div style={{ fontSize: 11, fontWeight: 700, color: "var(--fg)", marginBottom: 6 }}>Selector alternates</div>
                      <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
                        {current.event.selectorAlternates.map((selector, idx) => (
                          <code key={idx} style={{
                            color: "var(--muted)", background: "var(--bg)", border: "1px solid var(--border)",
                            borderRadius: 6, padding: "6px 8px", fontSize: 10, overflowX: "auto",
                          }}>
                            {selector}
                          </code>
                        ))}
                      </div>
                    </div>
                  )}
                  <div>
                    <div style={{ fontSize: 11, fontWeight: 700, color: "var(--fg)", marginBottom: 6 }}>Structured JSON</div>
                    <pre style={{
                      margin: 0, padding: "10px 12px", background: "var(--bg)", borderRadius: 6,
                      fontSize: 11, lineHeight: 1.5, color: "var(--fg)", overflowX: "auto",
                      whiteSpace: "pre-wrap", wordBreak: "break-word", border: "1px solid var(--border)",
                    }}>
                      {JSON.stringify(current.event, null, 2)}
                    </pre>
                  </div>
                  {b64 && (
                    <>
                      <div style={{ fontSize: 11, fontWeight: 700, color: "#fbbf24" }}>
                        Fallback screenshot{current.screenshotReason ? `: ${current.screenshotReason}` : ""}
                      </div>
                      <img
                        src={`data:image/png;base64,${b64}`}
                        alt={`Fallback screenshot for step ${current.index + 1}`}
                        style={{ width: "100%", borderRadius: 8, border: "1px solid var(--border)", background: "var(--bg)" }}
                      />
                      <a
                        href={`data:image/png;base64,${b64}`}
                        download={`fallback-step-${current.index + 1}.png`}
                        style={{ fontSize: 12, color: "var(--accent)", fontWeight: 600 }}
                      >
                        Download fallback screenshot
                      </a>
                    </>
                  )}
                  <div style={{ display: "flex", gap: 8, justifyContent: "center" }}>
                    <button
                      type="button"
                      disabled={selectedIdx <= 0}
                      onClick={() => onSelect(selectedIdx - 1)}
                      style={{ padding: "6px 14px", borderRadius: 6, border: "1px solid var(--border)", background: "var(--bg)", cursor: selectedIdx <= 0 ? "not-allowed" : "pointer", opacity: selectedIdx <= 0 ? 0.4 : 1 }}
                    >
                      ← Prev
                    </button>
                    <span style={{ fontSize: 12, color: "var(--muted)", alignSelf: "center" }}>
                      {selectedIdx + 1} / {steps.length}
                    </span>
                    <button
                      type="button"
                      disabled={selectedIdx >= steps.length - 1}
                      onClick={() => onSelect(selectedIdx + 1)}
                      style={{ padding: "6px 14px", borderRadius: 6, border: "1px solid var(--border)", background: "var(--bg)", cursor: selectedIdx >= steps.length - 1 ? "not-allowed" : "pointer", opacity: selectedIdx >= steps.length - 1 ? 0.4 : 1 }}
                    >
                      Next →
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
