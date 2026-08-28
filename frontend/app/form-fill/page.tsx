"use client";
import { useRef, useState } from "react";

const API = "http://127.0.0.1:8000";

type QuestionType =
  | "short_answer" | "paragraph" | "multiple_choice" | "dropdown"
  | "checkboxes" | "linear_scale" | "date" | "time" | "file_upload";

type Question = {
  id: number;
  title: string;
  description: string;
  type: QuestionType;
  required: boolean;
  options: string[];
  entry_id: string | null;
  scale_min?: number;
  scale_max?: number;
  scale_min_label?: string;
  scale_max_label?: string;
};

type ParsedForm = {
  title: string;
  action_url: string;
  questions: Question[];
  has_required_file_upload?: boolean;
  required_file_upload_fields?: string[];
};

type Answer = string | string[] | null;

type FilePayload = {
  entry_id: string;
  filename: string;
  mime_type: string;
  content_base64: string;
};

export default function FormFillPage() {
  const [url, setUrl] = useState("");
  const [form, setForm] = useState<ParsedForm | null>(null);
  const [answers, setAnswers] = useState<Answer[]>([]);
  const [filePayloads, setFilePayloads] = useState<Record<number, FilePayload>>({});
  const [unknownIndices, setUnknownIndices] = useState<Set<number>>(new Set());
  const [mode, setMode] = useState<"ai" | "manual">("ai");
  const [loading, setLoading] = useState(false);
  const [aiFilling, setAiFilling] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileRefs = useRef<Record<number, HTMLInputElement | null>>({});

  async function handleFetch() {
    if (!url.trim()) return;
    setLoading(true);
    setError(null);
    setForm(null);
    setSubmitted(false);
    try {
      const res = await fetch(`${API}/api/form/parse`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: url.trim() }),
      });
      if (!res.ok) {
        const e = await res.json();
        throw new Error(e.detail ?? "Failed to parse form");
      }
      const data: ParsedForm = await res.json();
      setForm(data);
      const blank: Answer[] = data.questions.map(() => null);
      setAnswers(blank);
      setFilePayloads({});
      setUnknownIndices(new Set());
      if (mode === "ai") triggerAiFill(data.questions, blank);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to fetch form");
    } finally {
      setLoading(false);
    }
  }

  async function triggerAiFill(questions: Question[], base: Answer[]) {
    setAiFilling(true);
    setError(null);
    try {
      const res = await fetch(`${API}/api/form/ai-fill`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ questions }),
      });
      if (!res.ok) throw new Error("AI fill failed");
      const data = await res.json();
      const filled = [...base];
      (data.answers as Answer[]).forEach((a, i) => { filled[i] = a; });
      setAnswers(filled);
      setUnknownIndices(new Set<number>(data.unknown_indices ?? []));
    } catch {
      setError("AI fill failed — you can fill the form manually.");
    } finally {
      setAiFilling(false);
    }
  }

  function handleModeSwitch(m: "ai" | "manual") {
    setMode(m);
    if (m === "ai" && form) {
      const blank: Answer[] = form.questions.map(() => null);
      setAnswers(blank);
      setUnknownIndices(new Set());
      triggerAiFill(form.questions, blank);
    } else if (m === "manual" && form) {
      setAnswers(form.questions.map(() => null));
      setUnknownIndices(new Set());
    }
  }

  function setAnswer(i: number, val: Answer) {
    setAnswers(prev => { const a = [...prev]; a[i] = val; return a; });
    setUnknownIndices(prev => { const s = new Set(prev); s.delete(i); return s; });
  }

  function toggleCheckbox(i: number, option: string) {
    const current = (answers[i] as string[] | null) ?? [];
    const next = current.includes(option)
      ? current.filter(v => v !== option)
      : [...current, option];
    setAnswer(i, next.length ? next : null);
  }

  async function handleSubmit() {
    if (!form) return;
    setSubmitting(true);
    setError(null);
    try {
      const responses = form.questions
        .map((q, i) => ({ entry_id: q.entry_id, value: answers[i], type: q.type }))
        .filter(r => r.entry_id && r.value !== null && r.value !== "" && r.type !== "file_upload");

      const files = Object.values(filePayloads);

      const res = await fetch(`${API}/api/form/submit`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action_url: form.action_url, responses, files }),
      });
      if (!res.ok) {
        const e = await res.json();
        throw new Error(e.detail ?? "Submission failed");
      }
      setSubmitted(true);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Submission failed");
    } finally {
      setSubmitting(false);
    }
  }

  const inputStyle = (highlight: boolean): React.CSSProperties => ({
    width: "100%", background: "var(--bg)", border: `1px solid ${highlight ? "#f97316" : "var(--border-2)"}`,
    borderRadius: 6, padding: "8px 10px", fontSize: 12, color: "var(--fg)",
    outline: "none", fontFamily: "inherit",
  });

  function renderField(q: Question, i: number) {
    const val = answers[i];
    const isUnknown = unknownIndices.has(i);
    const highlight = isUnknown && mode === "ai";

    const unknownBadge = highlight && (
      <span style={{ fontSize: 10, color: "#f97316", background: "#2a1800", border: "1px solid #7c3b00", borderRadius: 4, padding: "2px 7px", marginLeft: 8 }}>
        Needs your input
      </span>
    );

    const label = (
      <div style={{ display: "flex", alignItems: "center", marginBottom: 8 }}>
        <span style={{ fontSize: 12, fontWeight: 600, color: "var(--fg)" }}>
          {q.title}
          {q.required && <span style={{ color: "#f87171", marginLeft: 3 }}>*</span>}
        </span>
        {unknownBadge}
      </div>
    );
    const desc = q.description && (
      <p style={{ fontSize: 11, color: "var(--muted)", marginBottom: 8, marginTop: -4 }}>{q.description}</p>
    );

    let control: React.ReactNode;

    if (q.type === "short_answer") {
      control = (
        <input value={(val as string) ?? ""} onChange={e => setAnswer(i, e.target.value)}
          style={inputStyle(highlight)} placeholder="Your answer" />
      );
    } else if (q.type === "paragraph") {
      control = (
        <textarea value={(val as string) ?? ""} onChange={e => setAnswer(i, e.target.value)}
          rows={4} placeholder="Your answer"
          style={{ ...inputStyle(highlight), resize: "vertical" }} />
      );
    } else if (q.type === "multiple_choice" || q.type === "dropdown") {
      control = (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          {q.options.map(opt => {
            const selected = val === opt;
            return (
              <button key={opt} onClick={() => setAnswer(i, selected ? null : opt)}
                style={{
                  background: selected ? "var(--accent)" : "var(--bg)",
                  border: `1px solid ${selected ? "var(--accent)" : highlight ? "#f97316" : "var(--border-2)"}`,
                  borderRadius: 20, padding: "5px 14px", fontSize: 11,
                  color: selected ? "#fff" : "var(--fg)", cursor: "pointer",
                }}>
                {opt}
              </button>
            );
          })}
        </div>
      );
    } else if (q.type === "checkboxes") {
      const checked = (val as string[] | null) ?? [];
      control = (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {q.options.map(opt => {
            const isChecked = checked.includes(opt);
            return (
              <label key={opt} style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
                <div onClick={() => toggleCheckbox(i, opt)}
                  style={{
                    width: 16, height: 16, borderRadius: 4, flexShrink: 0,
                    background: isChecked ? "var(--accent)" : "var(--bg)",
                    border: `1.5px solid ${isChecked ? "var(--accent)" : highlight ? "#f97316" : "var(--border-2)"}`,
                    display: "flex", alignItems: "center", justifyContent: "center",
                  }}>
                  {isChecked && <span style={{ color: "#fff", fontSize: 10, lineHeight: 1 }}>✓</span>}
                </div>
                <span style={{ fontSize: 12, color: "var(--fg)" }}>{opt}</span>
              </label>
            );
          })}
        </div>
      );
    } else if (q.type === "linear_scale") {
      const min = q.scale_min ?? 1;
      const max = q.scale_max ?? 5;
      const nums = Array.from({ length: max - min + 1 }, (_, k) => k + min);
      control = (
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            {q.scale_min_label && (
              <span style={{ fontSize: 10, color: "var(--muted)", marginRight: 4 }}>{q.scale_min_label}</span>
            )}
            {nums.map(n => {
              const selected = val === String(n);
              return (
                <button key={n} onClick={() => setAnswer(i, selected ? null : String(n))}
                  style={{
                    width: 34, height: 34, borderRadius: 8, border: `1px solid ${selected ? "var(--accent)" : highlight ? "#f97316" : "var(--border-2)"}`,
                    background: selected ? "var(--accent)" : "var(--bg)",
                    color: selected ? "#fff" : "var(--fg)", fontSize: 12, fontWeight: 600, cursor: "pointer",
                  }}>
                  {n}
                </button>
              );
            })}
            {q.scale_max_label && (
              <span style={{ fontSize: 10, color: "var(--muted)", marginLeft: 4 }}>{q.scale_max_label}</span>
            )}
          </div>
        </div>
      );
    } else if (q.type === "date") {
      control = (
        <input type="date" value={(val as string) ?? ""}
          onChange={e => setAnswer(i, e.target.value)}
          style={inputStyle(highlight)} />
      );
    } else if (q.type === "time") {
      control = (
        <input type="time" value={(val as string) ?? ""}
          onChange={e => setAnswer(i, e.target.value)}
          style={inputStyle(highlight)} />
      );
    } else if (q.type === "file_upload") {
      const fp = filePayloads[i];
      control = (
        <div>
          <input type="file" ref={el => { fileRefs.current[i] = el; }}
            onChange={e => {
              const file = e.target.files?.[0];
              if (!file || !q.entry_id) return;
              setAnswer(i, file.name);
              const reader = new FileReader();
              reader.onload = () => {
                const dataUrl = reader.result as string;
                const b64 = dataUrl.split(",")[1];
                setFilePayloads(prev => ({
                  ...prev,
                  [i]: { entry_id: q.entry_id!, filename: file.name, mime_type: file.type || "application/octet-stream", content_base64: b64 },
                }));
              };
              reader.readAsDataURL(file);
            }}
            style={{ display: "none" }} />
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <button onClick={() => fileRefs.current[i]?.click()}
              style={{ background: "var(--bg)", border: `1px solid ${highlight ? "#f97316" : "var(--border-2)"}`, borderRadius: 6, padding: "6px 14px", fontSize: 11, color: "var(--muted)", cursor: "pointer" }}>
              Choose file
            </button>
            <span style={{ fontSize: 11, color: val ? "var(--fg)" : "var(--muted)" }}>
              {fp ? `✓ ${fp.filename}` : ((val as string | null) ?? "No file chosen")}
            </span>
          </div>
          <p style={{ fontSize: 10, color: "var(--muted)", marginTop: 6 }}>
            File will be uploaded to Google Drive and attached to the form response.
          </p>
        </div>
      );
    }

    return (
      <div key={q.id} style={{
        background: "var(--sidebar)", border: `1px solid ${highlight ? "#7c3b00" : "var(--border-2)"}`,
        borderRadius: 10, padding: "16px 18px",
      }}>
        {label}
        {desc}
        {control}
      </div>
    );
  }

  // ── Submitted success ──────────────────────────────────────────────────────
  if (submitted) return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%", background: "var(--bg)" }}>
      <div style={{ textAlign: "center" }}>
        <div style={{ fontSize: 48, marginBottom: 16 }}>✓</div>
        <h2 style={{ fontSize: 16, fontWeight: 600, color: "var(--fg)", marginBottom: 8 }}>Form Submitted</h2>
        <p style={{ fontSize: 12, color: "var(--muted)", marginBottom: 24 }}>Your response has been recorded.</p>
        <button onClick={() => { setSubmitted(false); setForm(null); setUrl(""); }}
          style={{ background: "var(--fg)", color: "var(--bg)", border: "none", borderRadius: 8, padding: "9px 22px", fontSize: 12, fontWeight: 600, cursor: "pointer" }}>
          Fill another form
        </button>
      </div>
    </div>
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", background: "var(--bg)" }}>

      {/* Error banner */}
      {error && (
        <div style={{ position: "absolute", top: 8, right: 8, zIndex: 50, background: "#2a1010", border: "1px solid #5a2020", borderRadius: 6, padding: "8px 14px", fontSize: 12, color: "#f87171" }}>
          {error}
          <button onClick={() => setError(null)} style={{ marginLeft: 8, background: "none", border: "none", color: "inherit", cursor: "pointer" }}>✕</button>
        </div>
      )}

      {/* Top bar */}
      <div style={{ padding: "12px 16px", borderBottom: "1px solid var(--border-2)", flexShrink: 0, display: "flex", alignItems: "center", gap: 10 }}>
        <input
          value={url} onChange={e => setUrl(e.target.value)}
          onKeyDown={e => e.key === "Enter" && handleFetch()}
          placeholder="Paste Google Form link…"
          style={{ flex: 1, background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "7px 12px", fontSize: 12, color: "var(--fg)", outline: "none" }}
        />
        <button onClick={handleFetch} disabled={loading || !url.trim()}
          style={{ background: "var(--fg)", color: "var(--bg)", border: "none", borderRadius: 6, padding: "7px 18px", fontSize: 12, fontWeight: 600, cursor: "pointer", opacity: loading || !url.trim() ? 0.5 : 1, whiteSpace: "nowrap" }}>
          {loading ? "Fetching…" : "Load Form"}
        </button>

        {form && (
          <>
            {/* Mode toggle */}
            <div style={{ display: "flex", background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, overflow: "hidden", flexShrink: 0 }}>
              {(["ai", "manual"] as const).map(m => (
                <button key={m} onClick={() => handleModeSwitch(m)}
                  style={{ padding: "6px 14px", fontSize: 11, fontWeight: 600, background: mode === m ? "var(--fg)" : "transparent", color: mode === m ? "var(--bg)" : "var(--muted)", border: "none", cursor: "pointer" }}>
                  {m === "ai" ? "✦ AI Fill" : "Manual"}
                </button>
              ))}
            </div>

            <button onClick={handleSubmit} disabled={submitting}
              style={{ background: "var(--accent)", color: "#fff", border: "none", borderRadius: 6, padding: "7px 18px", fontSize: 12, fontWeight: 600, cursor: "pointer", opacity: submitting ? 0.6 : 1, whiteSpace: "nowrap" }}>
              {submitting ? "Submitting…" : "Submit"}
            </button>
          </>
        )}
      </div>

      {/* Body */}
      {!form ? (
        <div style={{ display: "flex", alignItems: "center", justifyContent: "center", flex: 1 }}>
          {loading ? (
            <p style={{ color: "var(--muted)", fontSize: 13 }}>Fetching form…</p>
          ) : (
            <div style={{ textAlign: "center", maxWidth: 400 }}>
              <div style={{ fontSize: 36, marginBottom: 12 }}>📋</div>
              <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--fg)", marginBottom: 8 }}>Google Form Auto-Fill</h2>
              <p style={{ fontSize: 12, color: "var(--muted)", lineHeight: 1.6 }}>
                Paste a Google Form link above. AI Fill uses your knowledge base to answer — fields it doesn&apos;t know are highlighted for manual input.
              </p>
            </div>
          )}
        </div>
      ) : (
        <div style={{ flex: 1, overflowY: "auto", padding: "20px 24px" }}>

          {/* Form header */}
          <div style={{ marginBottom: 20 }}>
            <h1 style={{ fontSize: 18, fontWeight: 700, color: "var(--fg)", marginBottom: 4 }}>{form.title}</h1>
            {aiFilling && (
              <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, color: "var(--muted)" }}>
                <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: "50%", background: "var(--accent)", animation: "pulse 1.5s infinite" }} />
                AI is filling the form using your knowledge base…
              </div>
            )}
            {form.has_required_file_upload && (
              <div style={{ marginTop: 10, padding: "8px 12px", background: "#2a1800", border: "1px solid #7c3b00", borderRadius: 6, fontSize: 11, color: "#fb923c" }}>
                ⚠ This form has required file upload field(s): <strong>{form.required_file_upload_fields?.join(", ")}</strong>. File uploads cannot be automated — you will need to upload files manually in the form.
              </div>
            )}
            {!aiFilling && unknownIndices.size > 0 && mode === "ai" && (
              <p style={{ fontSize: 11, color: "#f97316" }}>
                {unknownIndices.size} field{unknownIndices.size > 1 ? "s" : ""} need your input (highlighted in orange).
              </p>
            )}
          </div>

          {/* Questions */}
          <div style={{ display: "flex", flexDirection: "column", gap: 14, maxWidth: 680 }}>
            {form.questions.map((q, i) => renderField(q, i))}
          </div>

          {/* Bottom submit */}
          <div style={{ marginTop: 24, paddingBottom: 32 }}>
            <button onClick={handleSubmit} disabled={submitting}
              style={{ background: "var(--accent)", color: "#fff", border: "none", borderRadius: 8, padding: "10px 28px", fontSize: 13, fontWeight: 600, cursor: "pointer", opacity: submitting ? 0.6 : 1 }}>
              {submitting ? "Submitting…" : "Submit Form"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
