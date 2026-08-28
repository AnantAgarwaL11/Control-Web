"use client";
import { useState } from "react";

type InputField = {
  field_name: string;
  question: string;
  kb_key: string;
};

type Props = {
  fields: InputField[];
  onSubmit: (answers: Record<string, string>) => void;
  onDismiss: () => void;
  submitting?: boolean;
};

export default function InputRequestModal({ fields, onSubmit, onDismiss, submitting: externalSubmitting }: Props) {
  const [answers, setAnswers] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map(f => [f.kb_key, ""]))
  );
  const [internalSaving, setInternalSaving] = useState(false);
  const saving = externalSubmitting ?? internalSaving;

  async function submit() {
    setInternalSaving(true);
    // Save each answered field to the knowledge base
    for (const field of fields) {
      const val = answers[field.kb_key];
      if (val?.trim()) {
        await fetch("http://127.0.0.1:8000/api/knowledge/entry", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ key: field.kb_key, value: val.trim() }),
        }).catch(() => {});
      }
    }
    setInternalSaving(false);
    onDismiss(); // Close modal immediately before continuing
    onSubmit(answers);
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(0,0,0,0.45)", backdropFilter: "blur(2px)" }}>
      <div className="w-full max-w-md rounded-2xl shadow-2xl overflow-hidden"
        style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>

        {/* Header */}
        <div className="px-6 py-4" style={{ borderBottom: "1px solid var(--border-2)", background: "var(--accent-bg)" }}>
          <div className="flex items-center gap-2 mb-0.5">
            <span className="text-base">🤔</span>
            <h2 className="text-sm font-semibold" style={{ fontFamily: "var(--font-syne)", color: "var(--fg)" }}>
              Agent needs your input
            </h2>
          </div>
          <p className="text-xs" style={{ color: "var(--muted)" }}>
            Answers will be saved to your Knowledge Base for future forms.
          </p>
        </div>

        {/* Fields */}
        <div className="p-6 space-y-4">
          {fields.map(field => (
            <div key={field.kb_key}>
              <label className="block text-xs font-medium mb-1" style={{ color: "var(--fg)" }}>
                {field.field_name}
                <span className="ml-1 font-normal" style={{ color: "var(--muted)" }}>
                  — {field.question}
                </span>
              </label>
              <input
                type="text"
                value={answers[field.kb_key] ?? ""}
                onChange={e => setAnswers(a => ({ ...a, [field.kb_key]: e.target.value }))}
                onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) submit(); }}
                placeholder="Your answer…"
                autoFocus={field === fields[0]}
                className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }}
              />
              <p className="text-xs mt-0.5" style={{ color: "var(--muted)" }}>
                Will be saved as <code style={{ color: "var(--accent)" }}>{field.kb_key}</code>
              </p>
            </div>
          ))}
        </div>

        {/* Actions */}
        <div className="px-6 pb-5 flex gap-2">
          <button onClick={submit} disabled={saving}
            className="flex-1 py-2.5 text-sm font-medium text-white rounded-lg transition-opacity"
            style={{ background: "var(--fg)", opacity: saving ? 0.6 : 1 }}>
            {saving ? "Saving…" : "Submit & Continue"}
          </button>
          <button onClick={onDismiss}
            className="px-4 py-2.5 text-sm rounded-lg transition-colors"
            style={{ border: "1px solid var(--border)", color: "var(--muted)" }}>
            Skip
          </button>
        </div>
      </div>
    </div>
  );
}
