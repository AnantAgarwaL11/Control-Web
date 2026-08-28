"use client";
import { useEffect, useState } from "react";

type Settings = {
  ai_provider: string;
  gemini_model: string;
  groq_model: string;
  max_agent_iterations: number;
  gemini_api_key_set: boolean;
  groq_api_key_set: boolean;
  mcp_connected: boolean;
  tools: { name: string; description: string }[];
};

const GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"];
const GROQ_MODELS = ["meta-llama/llama-4-scout-17b-16e-instruct", "llama-3.3-70b-versatile", "openai/gpt-oss-120b"];

export default function SettingsModal({ onClose }: { onClose: () => void }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [provider, setProvider] = useState<"gemini" | "groq">("gemini");
  const [geminiModel, setGeminiModel] = useState("");
  const [groqModel, setGroqModel] = useState("");
  const [iterations, setIterations] = useState(30);
  const [geminiApiKey, setGeminiApiKey] = useState("");
  const [groqApiKey, setGroqApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    fetch("http://127.0.0.1:8000/api/settings")
      .then(r => r.json())
      .then(d => {
        setSettings(d);
        setProvider(d.ai_provider === "groq" ? "groq" : "gemini");
        setGeminiModel(d.gemini_model);
        setGroqModel(d.groq_model);
        setIterations(d.max_agent_iterations);
      })
      .catch(() => {});
  }, []);

  async function save() {
    setSaving(true);
    const body: Record<string, unknown> = {
      ai_provider: provider,
      gemini_model: geminiModel,
      groq_model: groqModel,
      max_agent_iterations: iterations,
    };
    if (geminiApiKey) body.gemini_api_key = geminiApiKey;
    if (groqApiKey) body.groq_api_key = groqApiKey;
    await fetch("http://127.0.0.1:8000/api/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => {});
    setSaving(false); setSaved(true);
    setTimeout(() => setSaved(false), 2000);
  }

  const apiKeyConfigured = provider === "groq" ? settings?.groq_api_key_set : settings?.gemini_api_key_set;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center" style={{ background: "rgba(0,0,0,0.3)" }}
      onClick={onClose}>
      <div className="w-full max-w-lg max-h-[85vh] overflow-y-auto rounded-2xl shadow-2xl"
        style={{ background: "var(--surface)", border: "1px solid var(--border)" }}
        onClick={e => e.stopPropagation()}>

        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4" style={{ borderBottom: "1px solid var(--border-2)" }}>
          <h2 className="text-sm font-semibold" style={{ fontFamily: "var(--font-syne)" }}>Settings</h2>
          <button onClick={onClose} className="text-sm" style={{ color: "var(--muted)" }}>✕</button>
        </div>

        <div className="p-6 space-y-6">
          {/* Status */}
          <div className="flex items-center gap-3">
            <span className={`w-2 h-2 rounded-full ${settings?.mcp_connected ? "bg-green-500" : "bg-red-400"}`} />
            <span className="text-xs" style={{ color: "var(--muted)" }}>
              Chrome {settings?.mcp_connected ? "connected" : "disconnected"}
            </span>
            <span className="mx-2" style={{ color: "var(--border)" }}>·</span>
            <span className={`w-2 h-2 rounded-full ${apiKeyConfigured ? "bg-green-500" : "bg-yellow-400"}`} />
            <span className="text-xs" style={{ color: "var(--muted)" }}>
              API key {apiKeyConfigured ? "configured" : "not set"}
            </span>
          </div>

          {/* Provider */}
          <div>
            <label className="block text-xs font-medium mb-2" style={{ color: "var(--fg)" }}>AI Provider</label>
            <select value={provider} onChange={e => setProvider(e.target.value as "gemini" | "groq")}
              className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none"
              style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }}>
              <option value="gemini">Gemini</option>
              <option value="groq">Groq</option>
            </select>
          </div>

          {/* Model */}
          <div>
            <label className="block text-xs font-medium mb-2" style={{ color: "var(--fg)" }}>
              {provider === "groq" ? "Groq Model" : "Gemini Model"}
            </label>
            {provider === "groq" ? (
              <select value={groqModel} onChange={e => setGroqModel(e.target.value)}
                className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }}>
                {GROQ_MODELS.map(m => <option key={m} value={m}>{m}</option>)}
              </select>
            ) : (
              <select value={geminiModel} onChange={e => setGeminiModel(e.target.value)}
                className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }}>
                {GEMINI_MODELS.map(m => <option key={m} value={m}>{m}</option>)}
              </select>
            )}
          </div>

          {/* Iterations */}
          <div>
            <div className="flex justify-between mb-2">
              <label className="text-xs font-medium" style={{ color: "var(--fg)" }}>Max Iterations</label>
              <span className="text-xs font-mono" style={{ color: "var(--accent)" }}>{iterations}</span>
            </div>
            <input type="range" min={5} max={100} step={5} value={iterations}
              onChange={e => setIterations(Number(e.target.value))}
              className="w-full" style={{ accentColor: "var(--accent)" }} />
            <p className="text-xs mt-1" style={{ color: "var(--muted)" }}>Higher = handles more complex tasks, uses more quota</p>
          </div>

          {/* API Key */}
          {provider === "groq" ? (
            <div>
              <label className="block text-xs font-medium mb-2" style={{ color: "var(--fg)" }}>
                Groq API Key {settings?.groq_api_key_set && <span style={{ color: "var(--muted)" }}>(already set — enter to update)</span>}
              </label>
              <input type="password" placeholder="gsk_..." value={groqApiKey} onChange={e => setGroqApiKey(e.target.value)}
                className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none font-mono"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }} />
            </div>
          ) : (
            <div>
              <label className="block text-xs font-medium mb-2" style={{ color: "var(--fg)" }}>
                Gemini API Key {settings?.gemini_api_key_set && <span style={{ color: "var(--muted)" }}>(already set — enter to update)</span>}
              </label>
              <input type="password" placeholder="AIza..." value={geminiApiKey} onChange={e => setGeminiApiKey(e.target.value)}
                className="w-full text-sm rounded-lg px-3 py-2 focus:outline-none font-mono"
                style={{ border: "1px solid var(--border)", background: "var(--bg)", color: "var(--fg)" }} />
            </div>
          )}

          {/* Save */}
          <button onClick={save} disabled={saving}
            className="w-full py-2.5 text-sm font-medium text-white rounded-lg transition-opacity"
            style={{ background: "var(--fg)", opacity: saving ? 0.6 : 1 }}>
            {saved ? "✓ Saved" : saving ? "Saving…" : "Save Settings"}
          </button>

          {/* Tools list */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider mb-3" style={{ color: "var(--muted)", fontSize: 10 }}>
              Available Browser Tools ({settings?.tools.length ?? 0})
            </p>
            <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
              {settings?.tools.map(t => (
                <div key={t.name} className="flex gap-2">
                  <code className="text-xs px-1.5 py-0.5 rounded flex-shrink-0"
                    style={{ background: "var(--bg)", color: "var(--accent)", border: "1px solid var(--border)" }}>
                    {t.name}
                  </code>
                  <span className="text-xs line-clamp-1" style={{ color: "var(--muted)" }}>{t.description}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
