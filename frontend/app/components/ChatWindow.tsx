"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import MessageBubble from "./MessageBubble";
import InputRequestModal from "./InputRequestModal";

type Screenshot = { step: number; tool: string; data: string; mime_type: string };
type TraceItem = { step: number; kind: string; name?: string; input?: unknown; text?: string; is_error?: boolean; summary?: string };

type InputField = { field_name: string; question: string; kb_key: string };

type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  screenshots?: Screenshot[];
  tokens?: { input: number; output: number; total: number };
  trace?: TraceItem[];
  needs_input?: InputField[];
  scheduled_task?: Record<string, unknown> | null;
  created_at?: string;
};

type Props = {
  conversationId: string | null; // null = new chat
};

const API = "http://127.0.0.1:8000";

export default function ChatWindow({ conversationId }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState<{ mcp_connected: boolean; model: string } | null>(null);
  const [pendingInput, setPendingInput] = useState<InputField[] | null>(null);
  const [pendingConvId, setPendingConvId] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const router = useRouter();

  // Fetch health
  useEffect(() => {
    fetch(`${API}/health`).then(r => r.json()).then(setHealth).catch(() => {});
  }, []);

  // Load existing conversation — redirect to new chat if not found
  useEffect(() => {
    if (!conversationId) { setMessages([]); return; }
    fetch(`${API}/api/conversations/${conversationId}`)
      .then(r => {
        if (r.status === 404) { router.replace("/chat/new"); return null; }
        return r.json();
      })
      .then(d => { if (d) setMessages(d.messages ?? []); })
      .catch(() => {});
  }, [conversationId]);

  // Scroll to bottom on new messages
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  // Unified send function below

  async function handleInputSubmit(answers: Record<string, string>) {
    setPendingInput(null);
    if (!pendingConvId) return;
    // Auto-continue: send a follow-up message to resume form filling
    const answered = Object.entries(answers)
      .filter(([, v]) => v.trim())
      .map(([k, v]) => `${k}: ${v}`)
      .join(", ");
    setInput("");
    await send(`I have provided the missing information. Please continue filling the form. (${answered})`);
  }

  async function send(overrideText?: string) {
    const text = (overrideText ?? input).trim();
    if (!text || loading) return;
    if (!overrideText) setInput("");
    setLoading(true);
    const tempId = `temp-${Date.now()}`;
    setMessages(prev => [...prev, { id: tempId, role: "user", content: text }]);
    try {
      let convId = conversationId;
      const isNewConversation = !convId;
      if (!convId) {
        const res = await fetch(`${API}/api/conversations`, { method: "POST" });
        const data = await res.json();
        convId = data.id;
      }
      const res = await fetch(`${API}/api/conversations/${convId}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: text }),
      });
      if (!res.ok) { const err = await res.json(); throw new Error(err.detail ?? "Request failed"); }
      const data = await res.json();
      setMessages(prev => [...prev.filter(m => m.id !== tempId), data.user_message, data.assistant_message]);
      // Navigate only after the message round-trip completes, so the freshly-mounted
      // /chat/[id] page's own fetch sees the saved messages instead of an empty conversation.
      if (isNewConversation) router.replace(`/chat/${convId}`);
      if (data.assistant_message?.needs_input?.length > 0) {
        setPendingInput(data.assistant_message.needs_input);
        setPendingConvId(convId);
      }
    } catch (e: unknown) {
      const errText = e instanceof Error ? e.message : String(e);
      setMessages(prev => [...prev.filter(m => m.id !== tempId), { id: `err-${Date.now()}`, role: "assistant", content: `Error: ${errText}` }]);
    } finally {
      setLoading(false);
    }
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  }

  const isEmpty = messages.length === 0 && !loading;

  return (
    <>
    <div className="flex flex-col h-screen" style={{ background: "var(--bg)" }}>
      {/* Messages */}
      <div className="flex-1 overflow-y-auto px-6 py-6 space-y-5">
        {isEmpty && (
          <div className="flex flex-col items-center justify-center h-full gap-4">
            <div className="text-4xl">🌐</div>
            <div className="text-center">
              <h2 className="text-xl font-bold mb-1" style={{ fontFamily: "var(--font-syne)" }}>
                What can I browse for you?
              </h2>
              <p className="text-sm" style={{ color: "var(--muted)" }}>
                Ask me to navigate, scrape, screenshot, fill forms, or schedule any browser task.
              </p>
            </div>
            <div className="grid grid-cols-2 gap-2 mt-2 w-full max-w-md">
              {[
                "Go to cardekho.com and find XUV 700 price",
                "Take a screenshot of news.ycombinator.com",
                "Check my GitHub last commit",
                "Search for AI news on Google and summarise",
              ].map(s => (
                <button key={s} onClick={() => { setInput(s); textareaRef.current?.focus(); }}
                  className="text-left text-xs px-3 py-2.5 rounded-xl transition-colors"
                  style={{ background: "var(--surface)", border: "1px solid var(--border)", color: "var(--muted)" }}
                  onMouseEnter={e => (e.currentTarget.style.borderColor = "var(--accent-border)")}
                  onMouseLeave={e => (e.currentTarget.style.borderColor = "var(--border)")}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map(msg => <MessageBubble key={msg.id} message={msg} />)}

        {loading && (
          <div className="flex gap-3 items-start">
            <div className="w-7 h-7 rounded-lg flex items-center justify-center text-xs font-bold text-white flex-shrink-0"
              style={{ background: "var(--fg)" }}>W</div>
            <div className="flex items-center gap-1 px-4 py-3 rounded-2xl rounded-tl-sm"
              style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
              {[0,1,2].map(i => (
                <span key={i} className="w-1.5 h-1.5 rounded-full animate-bounce"
                  style={{ background: "var(--muted)", animationDelay: `${i*0.15}s` }} />
              ))}
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Input */}
      <div className="px-6 pb-5 pt-2">
        <div className="rounded-2xl overflow-hidden shadow-sm"
          style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
          <textarea ref={textareaRef} rows={3}
            placeholder="Ask Web Control to browse, scrape, click, screenshot anything…"
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            className="w-full px-4 pt-3 pb-1 text-sm resize-none focus:outline-none"
            style={{ background: "transparent", color: "var(--fg)", fontFamily: "var(--font-dm-sans)" }} />
          <div className="flex items-center justify-between px-3 pb-3 pt-1">
            <div className="flex items-center gap-2">
              <span className={`w-1.5 h-1.5 rounded-full ${health?.mcp_connected ? "bg-green-500" : "bg-red-400"}`} />
              <span className="text-xs" style={{ color: "var(--muted)" }}>
                {health?.mcp_connected ? `Chrome connected · ${health.model}` : "Chrome disconnected"}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs hidden sm:block" style={{ color: "var(--border)" }}>Enter to send · Shift+Enter for newline</span>
              <button onClick={() => send()} disabled={!input.trim() || loading}
                className="w-8 h-8 rounded-lg flex items-center justify-center text-sm text-white transition-opacity"
                style={{ background: "var(--fg)", opacity: !input.trim() || loading ? 0.4 : 1 }}>
                ↑
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    {/* Floating input request modal — shown on top of everything */}
    {pendingInput && pendingInput.length > 0 && (
      <InputRequestModal
        fields={pendingInput}
        onSubmit={handleInputSubmit}
        onDismiss={() => setPendingInput(null)}
      />
    )}
    </>
  );
}
