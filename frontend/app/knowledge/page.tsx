"use client";
import { useEffect, useState } from "react";

const API = "http://127.0.0.1:8000";

const SECTIONS: Record<string, { label: string; fields: { key: string; label: string; placeholder?: string; multiline?: boolean }[] }> = {
  personal: {
    label: "Personal Information",
    fields: [
      { key: "first_name", label: "First Name", placeholder: "Anchal" },
      { key: "last_name", label: "Last Name", placeholder: "Kumar" },
      { key: "full_name", label: "Full Name", placeholder: "Anchal Kumar Tarwey" },
      { key: "email", label: "Email", placeholder: "you@example.com" },
      { key: "phone", label: "Phone", placeholder: "+91 98765 43210" },
      { key: "date_of_birth", label: "Date of Birth", placeholder: "DD/MM/YYYY" },
      { key: "nationality", label: "Nationality", placeholder: "Indian" },
      { key: "address", label: "Address", placeholder: "Street address" },
      { key: "city", label: "City", placeholder: "Mumbai" },
      { key: "state", label: "State", placeholder: "Maharashtra" },
      { key: "postal_code", label: "Postal Code", placeholder: "400001" },
      { key: "country", label: "Country", placeholder: "India" },
    ],
  },
  professional: {
    label: "Professional Information",
    fields: [
      { key: "job_title", label: "Job Title", placeholder: "Software Developer" },
      { key: "current_company", label: "Current Company", placeholder: "Company name" },
      { key: "years_of_experience", label: "Years of Experience", placeholder: "3" },
      { key: "linkedin_url", label: "LinkedIn URL", placeholder: "https://linkedin.com/in/you" },
      { key: "github_url", label: "GitHub URL", placeholder: "https://github.com/you" },
      { key: "portfolio_url", label: "Portfolio URL", placeholder: "https://yoursite.com" },
      { key: "skills", label: "Skills", placeholder: "Python, React, TypeScript...", multiline: true },
      { key: "education", label: "Education", placeholder: "B.Tech Computer Science", multiline: true },
      { key: "university", label: "University", placeholder: "IIT Delhi" },
      { key: "degree", label: "Degree", placeholder: "Bachelor of Technology" },
      { key: "graduation_year", label: "Graduation Year", placeholder: "2022" },
      { key: "resume_summary", label: "Resume Summary / Bio", placeholder: "Brief professional summary...", multiline: true },
    ],
  },
};

type KB = { personal: Record<string, string>; professional: Record<string, string>; custom: Record<string, string> };

export default function KnowledgePage() {
  const [kb, setKb] = useState<KB | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [newKey, setNewKey] = useState("");
  const [newVal, setNewVal] = useState("");

  useEffect(() => {
    fetch(`${API}/api/knowledge`).then(r => r.json()).then(setKb).catch(() => {});
  }, []);

  function update(section: string, field: string, value: string) {
    setKb(prev => {
      if (!prev) return prev;
      return { ...prev, [section]: { ...((prev as Record<string, Record<string, string>>)[section] || {}), [field]: value } };
    });
  }

  async function save() {
    if (!kb) return;
    setSaving(true);
    await fetch(`${API}/api/knowledge`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(kb),
    }).catch(() => {});
    setSaving(false); setSaved(true);
    setTimeout(() => setSaved(false), 2000);
  }

  async function addCustom() {
    if (!newKey.trim() || !newVal.trim()) return;
    await fetch(`${API}/api/knowledge/entry`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: `custom.${newKey.trim()}`, value: newVal.trim() }),
    });
    setKb(prev => prev ? { ...prev, custom: { ...prev.custom, [newKey.trim()]: newVal.trim() } } : prev);
    setNewKey(""); setNewVal("");
  }

  async function removeCustom(key: string) {
    const updated = { ...kb?.custom };
    delete updated[key];
    const newKb = { ...kb, custom: updated } as KB;
    setKb(newKb);
    await fetch(`${API}/api/knowledge`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(newKb),
    });
  }

  if (!kb) return (
    <div className="flex items-center justify-center h-full" style={{ background: "var(--bg)" }}>
      <p className="text-sm" style={{ color: "var(--muted)" }}>Loading…</p>
    </div>
  );

  return (
    <div className="h-screen overflow-y-auto" style={{ background: "var(--bg)" }}>
      <div className="max-w-2xl mx-auto px-6 py-10">

        {/* Header */}
        <div className="flex items-start justify-between mb-8 gap-4">
          <div>
            <h1 className="text-3xl font-extrabold mb-1" style={{ fontFamily: "var(--font-syne)", color: "var(--fg)" }}>
              Knowledge Base
            </h1>
            <p className="text-sm" style={{ color: "var(--muted)" }}>
              Your personal info. The agent reads this when filling forms — it will ask you in-browser for anything missing.
            </p>
          </div>
          <button onClick={save} disabled={saving}
            className="flex-shrink-0 px-4 py-2 text-sm font-medium text-white rounded-lg transition-opacity"
            style={{ background: "var(--fg)", opacity: saving ? 0.6 : 1 }}>
            {saved ? "✓ Saved" : saving ? "Saving…" : "Save All"}
          </button>
        </div>

        {/* Sections */}
        {Object.entries(SECTIONS).map(([section, { label, fields }]) => (
          <div key={section} className="mb-8 rounded-2xl overflow-hidden"
            style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
            <div className="px-5 py-3" style={{ borderBottom: "1px solid var(--border-2)", background: "var(--accent-bg)" }}>
              <h2 className="text-xs font-semibold uppercase tracking-wider" style={{ color: "var(--accent)", letterSpacing: "0.07em" }}>
                {label}
              </h2>
            </div>
            <div className="p-5 grid grid-cols-2 gap-4">
              {fields.map(({ key, label: fieldLabel, placeholder, multiline }) => {
                const val = (kb[section as keyof KB] as Record<string, string>)?.[key] ?? "";
                return (
                  <div key={key} className={multiline ? "col-span-2" : ""}>
                    <label className="block text-xs font-medium mb-1" style={{ color: "var(--muted)" }}>
                      {fieldLabel}
                    </label>
                    {multiline ? (
                      <textarea rows={3} value={val} placeholder={placeholder}
                        onChange={e => update(section, key, e.target.value)}
                        className="w-full text-sm rounded-lg px-3 py-2 resize-none focus:outline-none"
                        style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)", fontFamily: "var(--font-dm-sans)" }} />
                    ) : (
                      <input type="text" value={val} placeholder={placeholder}
                        onChange={e => update(section, key, e.target.value)}
                        className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none"
                        style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }} />
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        ))}

        {/* Custom fields */}
        <div className="mb-8 rounded-2xl overflow-hidden"
          style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
          <div className="px-5 py-3" style={{ borderBottom: "1px solid var(--border-2)", background: "var(--accent-bg)" }}>
            <h2 className="text-xs font-semibold uppercase tracking-wider" style={{ color: "var(--accent)", letterSpacing: "0.07em" }}>
              Custom Fields
            </h2>
          </div>
          <div className="p-5">
            {Object.entries(kb.custom || {}).length === 0 && (
              <p className="text-xs mb-4" style={{ color: "var(--muted)" }}>
                No custom fields yet. They get added automatically when the agent asks you questions while filling forms.
              </p>
            )}
            <div className="space-y-2 mb-4">
              {Object.entries(kb.custom || {}).map(([key, value]) => (
                <div key={key} className="flex items-center gap-2 p-2 rounded-lg"
                  style={{ background: "var(--bg)", border: "1px solid var(--border)" }}>
                  <code className="text-xs px-2 py-0.5 rounded flex-shrink-0"
                    style={{ background: "var(--accent-bg)", color: "var(--accent)", border: "1px solid var(--accent-border)" }}>
                    {key}
                  </code>
                  <span className="text-sm flex-1 truncate" style={{ color: "var(--fg)" }}>{value}</span>
                  <button onClick={() => removeCustom(key)}
                    className="text-xs flex-shrink-0 hover:text-red-500 transition-colors"
                    style={{ color: "var(--muted)" }}>✕</button>
                </div>
              ))}
            </div>
            {/* Add custom */}
            <div className="flex gap-2">
              <input value={newKey} onChange={e => setNewKey(e.target.value)}
                placeholder="field name (e.g. cover_letter)"
                className="flex-1 text-xs rounded-lg px-3 py-2 focus:outline-none"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }} />
              <input value={newVal} onChange={e => setNewVal(e.target.value)}
                placeholder="value"
                className="flex-1 text-xs rounded-lg px-3 py-2 focus:outline-none"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }} />
              <button onClick={addCustom}
                className="px-3 py-2 text-xs font-medium text-white rounded-lg flex-shrink-0"
                style={{ background: "var(--fg)" }}>
                Add
              </button>
            </div>
          </div>
        </div>

        <button onClick={save} disabled={saving}
          className="w-full py-3 text-sm font-medium text-white rounded-xl transition-opacity"
          style={{ background: "var(--fg)", opacity: saving ? 0.6 : 1 }}>
          {saved ? "✓ All Changes Saved" : saving ? "Saving…" : "Save Knowledge Base"}
        </button>
      </div>
    </div>
  );
}
