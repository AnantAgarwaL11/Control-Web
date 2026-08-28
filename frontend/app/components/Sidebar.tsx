"use client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import SettingsModal from "./SettingsModal";
import { useAuth } from "@/context/AuthContext";

type Conversation = {
  id: string;
  title: string | null;
  updated_at: string | null;
  message_count: number;
};

function groupByDate(convs: Conversation[]) {
  const today = new Date(); today.setHours(0,0,0,0);
  const yesterday = new Date(today); yesterday.setDate(today.getDate()-1);
  const week = new Date(today); week.setDate(today.getDate()-7);
  const groups: Record<string, Conversation[]> = { Today: [], Yesterday: [], "Last 7 days": [], Older: [] };
  for (const c of convs) {
    const d = c.updated_at ? new Date(c.updated_at) : new Date(0);
    if (d >= today) groups["Today"].push(c);
    else if (d >= yesterday) groups["Yesterday"].push(c);
    else if (d >= week) groups["Last 7 days"].push(c);
    else groups["Older"].push(c);
  }
  return groups;
}

export default function Sidebar() {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [showSettings, setShowSettings] = useState(false);
  const params = useParams();
  const router = useRouter();
  const activeId = params?.id as string | undefined;
  const { agent, logout } = useAuth();

  async function fetchConvs() {
    try {
      const res = await fetch("http://127.0.0.1:8000/api/conversations");
      const data = await res.json();
      setConvs(data.conversations ?? []);
    } catch { /* backend may not be up yet */ }
  }

  useEffect(() => {
    fetchConvs();
    const t = setInterval(fetchConvs, 5000);
    return () => clearInterval(t);
  }, []);

  async function newChat() {
    try {
      const res = await fetch("http://127.0.0.1:8000/api/conversations", { method: "POST" });
      const data = await res.json();
      router.push(`/chat/${data.id}`);
    } catch { router.push("/chat/new"); }
  }

  async function deleteConv(e: React.MouseEvent, id: string) {
    e.preventDefault(); e.stopPropagation();
    await fetch(`http://127.0.0.1:8000/api/conversations/${id}`, { method: "DELETE" });
    fetchConvs();
    if (activeId === id) router.push("/chat/new");
  }

  const groups = groupByDate(convs);

  return (
    <>
      <aside style={{ width: 240, background: "var(--sidebar)", borderRight: "1px solid var(--border)" }}
        className="flex flex-col h-screen flex-shrink-0">

        {/* Logo + New Chat */}
        <div style={{ padding: "20px 16px 14px", borderBottom: "1px solid var(--border-2)" }}>
          <div className="text-base font-bold mb-3" style={{ fontFamily: "var(--font-syne)", letterSpacing: "-0.02em" }}>
            Web<span style={{ color: "var(--accent)" }}>Control</span>
          </div>
          <button onClick={newChat}
            className="w-full flex items-center gap-2 text-xs font-medium text-white rounded-lg px-3 py-2 transition-opacity hover:opacity-90"
            style={{ background: "var(--fg)" }}>
            <span className="text-base leading-none">+</span> New Chat
          </button>
        </div>

        {/* Conversation list */}
        <div className="flex-1 overflow-y-auto py-2" style={{ padding: "8px" }}>
          {convs.length === 0 && (
            <p className="text-xs text-center mt-8" style={{ color: "var(--muted)" }}>No conversations yet</p>
          )}
          {Object.entries(groups).map(([label, items]) =>
            items.length === 0 ? null : (
              <div key={label}>
                <p className="text-xs font-semibold uppercase tracking-wider px-2 py-1 mt-2"
                  style={{ color: "var(--muted)", fontSize: 10, letterSpacing: "0.07em" }}>{label}</p>
                {items.map(c => (
                  <Link key={c.id} href={`/chat/${c.id}`}
                    className="group flex items-center justify-between px-2 py-2 rounded-lg mb-0.5 transition-colors"
                    style={{ background: activeId === c.id ? "var(--border-2)" : "transparent" }}
                    onMouseEnter={e => { if (activeId !== c.id) (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; }}
                    onMouseLeave={e => { if (activeId !== c.id) (e.currentTarget as HTMLElement).style.background = "transparent"; }}>
                    <span className="text-xs line-clamp-1 flex-1" style={{ color: "var(--fg)" }}>
                      {c.title || "New conversation"}
                    </span>
                    <button onClick={e => deleteConv(e, c.id)}
                      className="opacity-0 group-hover:opacity-100 ml-1 text-xs transition-opacity hover:text-red-500"
                      style={{ color: "var(--muted)" }}>✕</button>
                  </Link>
                ))}
              </div>
            )
          )}
        </div>

        {/* Bottom nav */}
        <div style={{ padding: "8px", borderTop: "1px solid var(--border-2)" }}>
          <Link href="/scheduler"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>🗓</span> Scheduler
          </Link>
          <Link href="/train"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>⏺</span> Train
          </Link>
          <Link href="/knowledge"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>🧠</span> Knowledge Base
          </Link>
          <Link href="/attendance"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>🕐</span> Attendance
          </Link>
          <Link href="/form-fill"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>📋</span> Form Fill
          </Link>
          <Link href="/templates"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>⚡</span> Templates
          </Link>
          <Link href="/email"
            className="flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>✉</span> Email
          </Link>
          <button onClick={() => setShowSettings(true)}
            className="w-full flex items-center gap-2 text-xs font-medium px-2 py-2 rounded-lg transition-colors"
            style={{ color: "var(--muted)" }}
            onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
            onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "transparent"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
            <span>⚙️</span> Settings
          </button>

          {/* Agent info + logout */}
          {agent && (
            <div style={{
              display: "flex", alignItems: "center", justifyContent: "space-between",
              marginTop: 8, padding: "8px 8px 4px", borderTop: "1px solid var(--border-2)",
            }}>
              <span style={{ fontSize: 11, color: "var(--muted)", fontWeight: 500 }}>
                {agent.agentName}
              </span>
              <button
                onClick={logout}
                style={{
                  fontSize: 11, color: "var(--muted)", background: "none",
                  border: "none", cursor: "pointer", padding: "2px 6px",
                  borderRadius: 4,
                }}
                onMouseEnter={e => { (e.currentTarget as HTMLElement).style.color = "#dc2626"; }}
                onMouseLeave={e => { (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}
              >
                Sign out
              </button>
            </div>
          )}
        </div>
      </aside>

      {showSettings && <SettingsModal onClose={() => setShowSettings(false)} />}
    </>
  );
}
