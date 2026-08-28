"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { login } from "@/lib/bolofy";
import { useAuth } from "@/context/AuthContext";

export default function LoginPage() {
  const router = useRouter();
  const { signIn } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password.trim()) {
      setError("Username and password are required.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const result = await login(username.trim(), password.trim());
      await signIn({ token: result.token, agentId: result.agentId, agentName: result.agentName });
      router.replace("/chat/new");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Login failed. Check your credentials.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{
      minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center",
      background: "var(--bg)", fontFamily: "var(--font-dm-sans)",
    }}>
      <div style={{
        width: "100%", maxWidth: 380, padding: "40px 36px",
        background: "var(--surface)", border: "1px solid var(--border)",
        borderRadius: 16, boxShadow: "0 4px 24px rgba(0,0,0,0.06)",
      }}>
        {/* Logo / Title */}
        <div style={{ textAlign: "center", marginBottom: 32 }}>
          <div style={{
            width: 48, height: 48, borderRadius: 12, background: "var(--fg)",
            display: "flex", alignItems: "center", justifyContent: "center",
            margin: "0 auto 16px", fontSize: 22,
          }}>
            🌐
          </div>
          <h1 style={{
            fontSize: 22, fontWeight: 800, fontFamily: "var(--font-syne)",
            color: "var(--fg)", margin: 0,
          }}>
            Web Control
          </h1>
          <p style={{ fontSize: 13, color: "var(--muted)", marginTop: 6 }}>
            Sign in to continue
          </p>
        </div>

        {/* Error */}
        {error && (
          <div style={{
            background: "#fee2e2", border: "1px solid #fca5a5", color: "#991b1b",
            borderRadius: 8, padding: "10px 14px", fontSize: 13, marginBottom: 20,
          }}>
            {error}
          </div>
        )}

        {/* Form */}
        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: 16 }}>
            <label style={{
              display: "block", fontSize: 12, fontWeight: 600,
              color: "var(--fg)", marginBottom: 6,
            }}>
              Username
            </label>
            <input
              type="text"
              value={username}
              onChange={e => setUsername(e.target.value)}
              placeholder="anchal"
              autoComplete="username"
              autoFocus
              style={{
                width: "100%", border: "1px solid var(--border)", borderRadius: 8,
                padding: "10px 12px", fontSize: 14, outline: "none",
                background: "var(--bg)", color: "var(--fg)",
                fontFamily: "inherit", boxSizing: "border-box",
                transition: "border-color 0.15s",
              }}
              onFocus={e => (e.target.style.borderColor = "var(--fg)")}
              onBlur={e => (e.target.style.borderColor = "var(--border)")}
            />
          </div>

          <div style={{ marginBottom: 24 }}>
            <label style={{
              display: "block", fontSize: 12, fontWeight: 600,
              color: "var(--fg)", marginBottom: 6,
            }}>
              Password
            </label>
            <input
              type="password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              placeholder="••••••••"
              autoComplete="current-password"
              style={{
                width: "100%", border: "1px solid var(--border)", borderRadius: 8,
                padding: "10px 12px", fontSize: 14, outline: "none",
                background: "var(--bg)", color: "var(--fg)",
                fontFamily: "inherit", boxSizing: "border-box",
                transition: "border-color 0.15s",
              }}
              onFocus={e => (e.target.style.borderColor = "var(--fg)")}
              onBlur={e => (e.target.style.borderColor = "var(--border)")}
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            style={{
              width: "100%", background: "var(--fg)", color: "#fff",
              border: "none", borderRadius: 8, padding: "12px",
              fontSize: 14, fontWeight: 700, cursor: loading ? "not-allowed" : "pointer",
              opacity: loading ? 0.7 : 1, fontFamily: "inherit",
              transition: "opacity 0.15s",
            }}
          >
            {loading ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    </div>
  );
}
