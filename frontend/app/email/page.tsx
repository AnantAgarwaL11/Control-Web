"use client";
import { useEffect, useRef, useState } from "react";

const API = "http://127.0.0.1:8000";

type EmailSummary = {
  id: string;
  threadId: string;
  snippet: string;
  unread: boolean;
  from: string;
  subject: string;
  date: string;
};

type EmailDetail = EmailSummary & { to: string; body: string };
type GmailLabel = { id: string; name: string };
type Account = { email: string };

type Status = {
  connected: boolean;
  accounts: Account[];
  active_account: string | null;
  email: string | null;
};

const TONES = ["Professional", "Friendly", "Formal", "Casual", "Brief"] as const;
type Tone = (typeof TONES)[number];

const BUILTIN_LABELS = ["INBOX", "SENT", "IMPORTANT", "SPAM", "DRAFT"];

export default function EmailPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [emails, setEmails] = useState<EmailSummary[]>([]);
  const [labels, setLabels] = useState<GmailLabel[]>([]);
  const [selectedLabel, setSelectedLabel] = useState("INBOX");
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<"all" | "unread">("all");
  const [openEmail, setOpenEmail] = useState<EmailDetail | null>(null);
  const [loadingEmail, setLoadingEmail] = useState(false);
  const [emailSummary, setEmailSummary] = useState<string | null>(null);
  const [summarizing, setSummarizing] = useState(false);
  const [replyTone, setReplyTone] = useState<Tone>("Professional");
  const [replyPrompt, setReplyPrompt] = useState("");
  const [replyDraft, setReplyDraft] = useState("");
  const [generatingReply, setGeneratingReply] = useState(false);
  const [sendingReply, setSendingReply] = useState(false);
  const [savingDraft, setSavingDraft] = useState(false);
  const [showCompose, setShowCompose] = useState(false);
  const [composeTo, setComposeTo] = useState("");
  const [composeSubject, setComposeSubject] = useState("");
  const [composeBody, setComposeBody] = useState("");
  const [composePrompt, setComposePrompt] = useState("");
  const [composeTone, setComposeTone] = useState<Tone>("Professional");
  const [generatingCompose, setGeneratingCompose] = useState(false);
  const [sendingCompose, setSendingCompose] = useState(false);
  const [savingComposeDraft, setSavingComposeDraft] = useState(false);
  const [showAccountMenu, setShowAccountMenu] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const searchRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    fetch(`${API}/api/email/status`)
      .then(r => r.json())
      .then((d: Status) => {
        setStatus(d);
        if (d.connected) { loadEmails(); loadLabels(); }
      })
      .catch(() => setStatus({ connected: false, accounts: [], active_account: null, email: null }));
  }, []);

  useEffect(() => () => {
    if (pollingRef.current) clearInterval(pollingRef.current);
    if (searchRef.current) clearTimeout(searchRef.current);
  }, []);

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (accountMenuRef.current && !accountMenuRef.current.contains(e.target as Node)) {
        setShowAccountMenu(false);
      }
    }
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  function loadEmails(q = "", label = selectedLabel) {
    const p = new URLSearchParams({ label, maxResults: "25" });
    if (q) p.set("q", q);
    fetch(`${API}/api/email/messages?${p}`)
      .then(r => r.json())
      .then(d => setEmails(d.messages ?? []))
      .catch(() => setError("Failed to load emails"));
  }

  function loadLabels() {
    fetch(`${API}/api/email/labels`)
      .then(r => r.json())
      .then(d => setLabels((d.labels ?? []).filter((l: GmailLabel) => !BUILTIN_LABELS.includes(l.id))))
      .catch(() => {});
  }

  function handleSearch(v: string) {
    setSearch(v);
    if (searchRef.current) clearTimeout(searchRef.current);
    searchRef.current = setTimeout(() => loadEmails(v), 400);
  }

  function handleLabelChange(label: string) {
    setSelectedLabel(label);
    loadEmails("", label);
  }

  async function startConnect() {
    try {
      const res = await fetch(`${API}/api/email/auth/start`, { method: "POST" });
      if (!res.ok) { setError("OAuth credentials not configured on the server."); return; }
      const { auth_url } = await res.json();
      window.open(auth_url, "_blank");
      pollingRef.current = setInterval(async () => {
        const r = await fetch(`${API}/api/email/status`);
        const d: Status = await r.json();
        if (d.connected) {
          clearInterval(pollingRef.current!);
          pollingRef.current = null;
          setStatus(d);
          loadEmails();
          loadLabels();
        }
      }, 2000);
    } catch {
      setError("Failed to start Gmail auth");
    }
  }

  async function handleSwitchAccount(email: string) {
    setShowAccountMenu(false);
    await fetch(`${API}/api/email/account/switch`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    const d: Status = await fetch(`${API}/api/email/status`).then(r => r.json());
    setStatus(d);
    setEmails([]);
    setOpenEmail(null);
    loadEmails();
    loadLabels();
  }

  async function handleDisconnect(email: string) {
    setShowAccountMenu(false);
    await fetch(`${API}/api/email/auth/disconnect`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    const d: Status = await fetch(`${API}/api/email/status`).then(r => r.json());
    setStatus(d);
    if (!d.connected) {
      setEmails([]);
      setOpenEmail(null);
    } else {
      loadEmails();
      loadLabels();
    }
  }

  async function openEmailDetail(id: string) {
    setLoadingEmail(true);
    setOpenEmail(null);
    setEmailSummary(null);
    setReplyDraft("");
    setReplyPrompt("");
    try {
      const d = await fetch(`${API}/api/email/messages/${id}`).then(r => r.json());
      setOpenEmail(d);
    } catch {
      setError("Failed to load email");
    } finally {
      setLoadingEmail(false);
    }
  }

  async function handleSummarize() {
    if (!openEmail) return;
    setSummarizing(true);
    try {
      const d = await fetch(`${API}/api/email/ai/summarize`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message_id: openEmail.id }),
      }).then(r => r.json());
      setEmailSummary(d.summary);
    } catch {
      setError("Failed to summarize");
    } finally { setSummarizing(false); }
  }

  async function handleGenerateReply() {
    if (!openEmail) return;
    setGeneratingReply(true);
    try {
      const d = await fetch(`${API}/api/email/ai/reply`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message_id: openEmail.id, prompt: replyPrompt, tone: replyTone }),
      }).then(r => r.json());
      setReplyDraft(d.reply);
    } catch {
      setError("Failed to generate reply");
    } finally { setGeneratingReply(false); }
  }

  async function handleSendReply() {
    if (!openEmail || !replyDraft) return;
    setSendingReply(true);
    try {
      await fetch(`${API}/api/email/send`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to: openEmail.from,
          subject: openEmail.subject.startsWith("Re:") ? openEmail.subject : `Re: ${openEmail.subject}`,
          body: replyDraft,
          reply_to_message_id: openEmail.id,
        }),
      });
      setOpenEmail(null);
      loadEmails();
    } catch {
      setError("Failed to send reply");
    } finally { setSendingReply(false); }
  }

  async function handleSaveDraft() {
    if (!openEmail || !replyDraft) return;
    setSavingDraft(true);
    try {
      await fetch(`${API}/api/email/draft`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to: openEmail.from,
          subject: openEmail.subject.startsWith("Re:") ? openEmail.subject : `Re: ${openEmail.subject}`,
          body: replyDraft,
          reply_to_message_id: openEmail.id,
        }),
      });
      setOpenEmail(null);
    } catch {
      setError("Failed to save draft");
    } finally { setSavingDraft(false); }
  }

  async function handleGenerateCompose() {
    if (!composePrompt) return;
    setGeneratingCompose(true);
    try {
      const d = await fetch(`${API}/api/email/ai/reply`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: composePrompt, tone: composeTone }),
      }).then(r => r.json());
      setComposeBody(d.reply);
    } catch {
      setError("Failed to generate email body");
    } finally { setGeneratingCompose(false); }
  }

  async function handleSendCompose() {
    if (!composeTo || !composeBody) return;
    setSendingCompose(true);
    try {
      await fetch(`${API}/api/email/send`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ to: composeTo, subject: composeSubject, body: composeBody }),
      });
      setShowCompose(false);
      setComposeTo(""); setComposeSubject(""); setComposeBody(""); setComposePrompt("");
    } catch {
      setError("Failed to send");
    } finally { setSendingCompose(false); }
  }

  async function handleSaveComposeDraft() {
    if (!composeTo || !composeBody) return;
    setSavingComposeDraft(true);
    try {
      await fetch(`${API}/api/email/draft`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ to: composeTo, subject: composeSubject, body: composeBody }),
      });
      setShowCompose(false);
      setComposeTo(""); setComposeSubject(""); setComposeBody(""); setComposePrompt("");
    } catch {
      setError("Failed to save draft");
    } finally { setSavingComposeDraft(false); }
  }

  const displayed = tab === "unread" ? emails.filter(e => e.unread) : emails;

  const errorBanner = error && (
    <div style={{ position: "absolute", top: 8, right: 8, zIndex: 50, background: "#2a1010", border: "1px solid #5a2020", borderRadius: 6, padding: "8px 14px", fontSize: 12, color: "#f87171" }}>
      {error}
      <button onClick={() => setError(null)} style={{ marginLeft: 8, color: "inherit", background: "none", border: "none", cursor: "pointer" }}>✕</button>
    </div>
  );

  if (status === null) return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%" }}>
      <p style={{ color: "var(--muted)", fontSize: 13 }}>Loading...</p>
    </div>
  );

  if (!status.connected) return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%", background: "var(--bg)", position: "relative" }}>
      {errorBanner}
      <div style={{ background: "var(--sidebar)", border: "1px solid var(--border)", borderRadius: 12, padding: "40px 48px", textAlign: "center", maxWidth: 380 }}>
        <div style={{ fontSize: 36, marginBottom: 16 }}>✉️</div>
        <h2 style={{ fontSize: 16, fontWeight: 600, marginBottom: 8, color: "var(--fg)" }}>Connect your Gmail</h2>
        <p style={{ fontSize: 12, color: "var(--muted)", lineHeight: 1.6, marginBottom: 20 }}>
          Sign in with Google to read emails, draft AI replies, and send — all without leaving the app.
        </p>
        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 24, textAlign: "left" }}>
          {["Read your inbox & messages", "Send emails on your behalf", "Create & save drafts"].map(s => (
            <div key={s} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 11, color: "var(--muted)" }}>
              <span style={{ color: "#4ade80" }}>✓</span> {s}
            </div>
          ))}
        </div>
        <button onClick={startConnect}
          style={{ background: "var(--fg)", color: "var(--bg)", border: "none", borderRadius: 8, padding: "10px 24px", fontSize: 12, fontWeight: 600, cursor: "pointer" }}>
          Connect Gmail
        </button>
      </div>
    </div>
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", background: "var(--bg)", position: "relative" }}>
      {errorBanner}

      {/* Toolbar */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 16px", borderBottom: "1px solid var(--border-2)", flexShrink: 0 }}>

        {/* Account switcher */}
        <div ref={accountMenuRef} style={{ position: "relative", flexShrink: 0 }}>
          <button onClick={() => setShowAccountMenu(v => !v)}
            style={{ display: "flex", alignItems: "center", gap: 6, background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "5px 10px", fontSize: 11, color: "var(--fg)", cursor: "pointer", whiteSpace: "nowrap" }}>
            <div style={{ width: 6, height: 6, borderRadius: "50%", background: "#4ade80", flexShrink: 0 }} />
            <span style={{ maxWidth: 140, overflow: "hidden", textOverflow: "ellipsis" }}>{status.active_account}</span>
            <span style={{ color: "var(--muted)", fontSize: 9 }}>▾</span>
          </button>

          {showAccountMenu && (
            <div style={{ position: "absolute", top: "calc(100% + 6px)", left: 0, background: "var(--sidebar)", border: "1px solid var(--border)", borderRadius: 8, minWidth: 240, zIndex: 30, overflow: "hidden", boxShadow: "0 8px 24px rgba(0,0,0,0.3)" }}>
              <div style={{ padding: "6px 10px 4px", fontSize: 10, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.06em", borderBottom: "1px solid var(--border-2)" }}>
                Connected accounts
              </div>
              {status.accounts.map(acc => (
                <div key={acc.email} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "8px 10px", borderBottom: "1px solid var(--border-2)" }}>
                  <button onClick={() => handleSwitchAccount(acc.email)}
                    style={{ display: "flex", alignItems: "center", gap: 6, background: "none", border: "none", cursor: "pointer", flex: 1, textAlign: "left" }}>
                    <div style={{ width: 5, height: 5, borderRadius: "50%", background: acc.email === status.active_account ? "#4ade80" : "var(--border-2)", flexShrink: 0 }} />
                    <span style={{ fontSize: 11, color: acc.email === status.active_account ? "var(--fg)" : "var(--muted)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {acc.email}
                    </span>
                  </button>
                  <button onClick={() => handleDisconnect(acc.email)}
                    style={{ background: "none", border: "none", color: "var(--muted)", fontSize: 10, cursor: "pointer", padding: "2px 6px", borderRadius: 4, flexShrink: 0 }}
                    onMouseEnter={e => (e.currentTarget.style.color = "#f87171")}
                    onMouseLeave={e => (e.currentTarget.style.color = "var(--muted)")}>
                    Remove
                  </button>
                </div>
              ))}
              <button onClick={() => { setShowAccountMenu(false); startConnect(); }}
                style={{ width: "100%", display: "flex", alignItems: "center", gap: 8, padding: "8px 10px", background: "none", border: "none", cursor: "pointer", fontSize: 11, color: "var(--muted)", textAlign: "left" }}
                onMouseEnter={e => { (e.currentTarget as HTMLElement).style.background = "var(--border-2)"; (e.currentTarget as HTMLElement).style.color = "var(--fg)"; }}
                onMouseLeave={e => { (e.currentTarget as HTMLElement).style.background = "none"; (e.currentTarget as HTMLElement).style.color = "var(--muted)"; }}>
                <span style={{ fontSize: 14, lineHeight: 1 }}>+</span> Add Gmail account
              </button>
            </div>
          )}
        </div>

        <input value={search} onChange={e => handleSearch(e.target.value)} placeholder="🔍 Search emails..."
          style={{ flex: 1, background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "6px 12px", fontSize: 12, color: "var(--fg)", outline: "none" }} />
        <select value={selectedLabel} onChange={e => handleLabelChange(e.target.value)}
          style={{ background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "6px 10px", fontSize: 11, color: "var(--muted)", cursor: "pointer" }}>
          {BUILTIN_LABELS.map(l => <option key={l} value={l}>{l.charAt(0) + l.slice(1).toLowerCase()}</option>)}
          {labels.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
        </select>
        <button onClick={() => setShowCompose(true)}
          style={{ background: "var(--fg)", color: "var(--bg)", border: "none", borderRadius: 6, padding: "6px 14px", fontSize: 11, fontWeight: 600, cursor: "pointer", whiteSpace: "nowrap" }}>
          + Compose
        </button>
      </div>

      {/* Tabs */}
      <div style={{ display: "flex", gap: 2, padding: "0 16px", borderBottom: "1px solid var(--border-2)", flexShrink: 0 }}>
        {(["all", "unread"] as const).map(t => (
          <button key={t} onClick={() => setTab(t)}
            style={{ padding: "8px 14px", fontSize: 11, color: tab === t ? "var(--fg)" : "var(--muted)", background: "none", border: "none", borderBottom: tab === t ? "2px solid var(--accent)" : "2px solid transparent", cursor: "pointer", textTransform: "capitalize" }}>
            {t}
          </button>
        ))}
      </div>

      {/* Email list */}
      <div style={{ flex: 1, overflowY: "auto" }}>
        {displayed.length === 0 && (
          <p style={{ textAlign: "center", color: "var(--muted)", fontSize: 12, marginTop: 48 }}>No emails found.</p>
        )}
        {displayed.map(email => (
          <div key={email.id} onClick={() => openEmailDetail(email.id)}
            style={{ display: "flex", alignItems: "flex-start", gap: 12, padding: "12px 16px", borderBottom: "1px solid var(--border-2)", cursor: "pointer" }}
            onMouseEnter={e => (e.currentTarget.style.background = "var(--sidebar)")}
            onMouseLeave={e => (e.currentTarget.style.background = "transparent")}>
            <div style={{ width: 7, height: 7, borderRadius: "50%", background: email.unread ? "var(--accent)" : "transparent", border: email.unread ? "none" : "1px solid var(--border-2)", flexShrink: 0, marginTop: 5 }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 2 }}>
                <span style={{ fontSize: 12, color: email.unread ? "var(--fg)" : "var(--muted)", fontWeight: email.unread ? 600 : 400 }}>{email.from}</span>
                <span style={{ fontSize: 10, color: "var(--muted)", flexShrink: 0 }}>{email.date.slice(0, 16)}</span>
              </div>
              <div style={{ fontSize: 12, color: email.unread ? "var(--fg)" : "var(--muted)", marginBottom: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{email.subject}</div>
              <div style={{ fontSize: 11, color: "var(--muted)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{email.snippet}</div>
            </div>
            <button onClick={e => { e.stopPropagation(); openEmailDetail(email.id); }}
              style={{ background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 4, padding: "3px 8px", fontSize: 10, color: "var(--muted)", cursor: "pointer", flexShrink: 0, whiteSpace: "nowrap" }}>
              ✦ AI Reply
            </button>
          </div>
        ))}
      </div>

      {/* Email detail drawer */}
      {(openEmail || loadingEmail) && (
        <>
          <div onClick={() => setOpenEmail(null)} style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.4)", zIndex: 10 }} />
          <div style={{ position: "fixed", top: 0, right: 0, bottom: 0, width: 520, background: "var(--sidebar)", borderLeft: "1px solid var(--border)", zIndex: 11, display: "flex", flexDirection: "column", overflowY: "auto" }}>
            {loadingEmail ? (
              <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%" }}>
                <p style={{ color: "var(--muted)", fontSize: 13 }}>Loading...</p>
              </div>
            ) : openEmail && (
              <>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "14px 18px", borderBottom: "1px solid var(--border-2)", flexShrink: 0 }}>
                  <h3 style={{ fontSize: 13, fontWeight: 600, color: "var(--fg)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1 }}>{openEmail.subject}</h3>
                  <button onClick={() => setOpenEmail(null)} style={{ background: "none", border: "none", color: "var(--muted)", fontSize: 18, cursor: "pointer", padding: "2px 6px", marginLeft: 8 }}>✕</button>
                </div>
                <div style={{ padding: 18, overflowY: "auto", flex: 1 }}>
                  <p style={{ fontSize: 11, color: "var(--muted)", marginBottom: 3 }}>From: <span style={{ color: "var(--fg)" }}>{openEmail.from}</span></p>
                  <p style={{ fontSize: 11, color: "var(--muted)", marginBottom: 3 }}>To: <span style={{ color: "var(--fg)" }}>{openEmail.to}</span></p>
                  <p style={{ fontSize: 11, color: "var(--muted)", marginBottom: 14 }}>Date: <span style={{ color: "var(--fg)" }}>{openEmail.date}</span></p>
                  <div style={{ fontSize: 12, color: "var(--fg)", lineHeight: 1.7, marginBottom: 14, padding: 14, background: "var(--bg)", borderRadius: 8, border: "1px solid var(--border-2)", whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                    {openEmail.body}
                  </div>

                  {emailSummary ? (
                    <div style={{ background: "#0d1a14", border: "1px solid #1a3a2a", borderRadius: 6, padding: "10px 14px", fontSize: 11, color: "#6ee7b7", lineHeight: 1.6, marginBottom: 14 }}>
                      {emailSummary}
                    </div>
                  ) : (
                    <button onClick={handleSummarize} disabled={summarizing}
                      style={{ background: "var(--bg)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "6px 12px", fontSize: 11, color: "var(--muted)", cursor: "pointer", marginBottom: 14, opacity: summarizing ? 0.6 : 1 }}>
                      {summarizing ? "Summarizing..." : "✦ Summarize this email"}
                    </button>
                  )}

                  {/* AI Reply panel */}
                  <div style={{ background: "var(--bg)", border: "1px solid var(--border-2)", borderRadius: 8, padding: 14 }}>
                    <div style={{ fontSize: 11, fontWeight: 600, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 12 }}>✦ AI Reply</div>
                    <div style={{ fontSize: 10, color: "var(--muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: "0.05em" }}>Tone</div>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 12 }}>
                      {TONES.map(t => (
                        <button key={t} onClick={() => setReplyTone(t)}
                          style={{ background: replyTone === t ? "#1e1e3a" : "var(--sidebar)", border: `1px solid ${replyTone === t ? "#4f46e5" : "var(--border-2)"}`, borderRadius: 20, padding: "4px 12px", fontSize: 10, color: replyTone === t ? "#a5b4fc" : "var(--muted)", cursor: "pointer" }}>
                          {t}
                        </button>
                      ))}
                    </div>
                    <div style={{ fontSize: 10, color: "var(--muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: "0.05em" }}>What should the reply say?</div>
                    <textarea value={replyPrompt} onChange={e => setReplyPrompt(e.target.value)} rows={2}
                      placeholder="e.g. Confirm 3pm works, keep it brief"
                      style={{ width: "100%", background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "8px 10px", fontSize: 12, color: "var(--fg)", resize: "none", outline: "none", fontFamily: "inherit" }} />
                    <button onClick={handleGenerateReply} disabled={generatingReply}
                      style={{ background: "var(--fg)", color: "var(--bg)", border: "none", borderRadius: 6, padding: "7px 16px", fontSize: 11, fontWeight: 600, cursor: "pointer", marginTop: 10, opacity: generatingReply ? 0.6 : 1 }}>
                      {generatingReply ? "Generating..." : "Generate Reply"}
                    </button>
                    {replyDraft && (
                      <>
                        <textarea value={replyDraft} onChange={e => setReplyDraft(e.target.value)} rows={6}
                          style={{ width: "100%", background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: 10, fontSize: 12, color: "var(--fg)", resize: "none", outline: "none", fontFamily: "inherit", marginTop: 12, lineHeight: 1.6 }} />
                        <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                          <button onClick={handleSendReply} disabled={sendingReply}
                            style={{ background: "var(--accent)", color: "#fff", border: "none", borderRadius: 6, padding: "7px 18px", fontSize: 11, fontWeight: 600, cursor: "pointer", opacity: sendingReply ? 0.6 : 1 }}>
                            {sendingReply ? "Sending..." : "Send"}
                          </button>
                          <button onClick={handleSaveDraft} disabled={savingDraft}
                            style={{ background: "var(--sidebar)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "7px 14px", fontSize: 11, color: "var(--muted)", cursor: "pointer", opacity: savingDraft ? 0.6 : 1 }}>
                            {savingDraft ? "Saving..." : "Save Draft"}
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
        </>
      )}

      {/* Compose modal */}
      {showCompose && (
        <div style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.5)", zIndex: 20, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <div style={{ background: "var(--sidebar)", border: "1px solid var(--border)", borderRadius: 12, width: 500, display: "flex", flexDirection: "column", overflow: "hidden" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "14px 18px", borderBottom: "1px solid var(--border-2)" }}>
              <h3 style={{ fontSize: 13, fontWeight: 600, color: "var(--fg)" }}>New Email</h3>
              <button onClick={() => { setShowCompose(false); setComposeTo(""); setComposeSubject(""); setComposeBody(""); setComposePrompt(""); }}
                style={{ background: "none", border: "none", color: "var(--muted)", fontSize: 18, cursor: "pointer" }}>✕</button>
            </div>
            <div style={{ padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
              {[
                { label: "To", value: composeTo, set: setComposeTo, placeholder: "recipient@example.com" },
                { label: "Subject", value: composeSubject, set: setComposeSubject, placeholder: "Subject" },
              ].map(({ label, value, set, placeholder }) => (
                <div key={label}>
                  <div style={{ fontSize: 10, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 4 }}>{label}</div>
                  <input value={value} onChange={e => set(e.target.value)} placeholder={placeholder}
                    style={{ width: "100%", background: "var(--bg)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "7px 10px", fontSize: 12, color: "var(--fg)", outline: "none", fontFamily: "inherit" }} />
                </div>
              ))}
              <div>
                <div style={{ fontSize: 10, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 4 }}>AI Assist</div>
                <div style={{ display: "flex", gap: 8 }}>
                  <input value={composePrompt} onChange={e => setComposePrompt(e.target.value)}
                    placeholder='e.g. "Follow up on the meeting, ask for timeline"'
                    style={{ flex: 1, background: "var(--bg)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "7px 10px", fontSize: 12, color: "var(--fg)", outline: "none", fontFamily: "inherit" }} />
                  <button onClick={handleGenerateCompose} disabled={generatingCompose || !composePrompt}
                    style={{ background: "#1e1e3a", border: "1px solid #4f46e5", borderRadius: 6, padding: "7px 14px", fontSize: 11, color: "#a5b4fc", cursor: "pointer", fontWeight: 600, whiteSpace: "nowrap", opacity: generatingCompose ? 0.6 : 1 }}>
                    {generatingCompose ? "..." : "✦ Generate"}
                  </button>
                </div>
              </div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {TONES.map(t => (
                  <button key={t} onClick={() => setComposeTone(t)}
                    style={{ background: composeTone === t ? "#1e1e3a" : "var(--bg)", border: `1px solid ${composeTone === t ? "#4f46e5" : "var(--border-2)"}`, borderRadius: 20, padding: "4px 12px", fontSize: 10, color: composeTone === t ? "#a5b4fc" : "var(--muted)", cursor: "pointer" }}>
                    {t}
                  </button>
                ))}
              </div>
              <div>
                <div style={{ fontSize: 10, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 4 }}>Body</div>
                <textarea value={composeBody} onChange={e => setComposeBody(e.target.value)} rows={6}
                  placeholder="Write your email here, or use AI Assist above..."
                  style={{ width: "100%", background: "var(--bg)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "8px 10px", fontSize: 12, color: "var(--fg)", resize: "none", outline: "none", fontFamily: "inherit" }} />
              </div>
            </div>
            <div style={{ padding: "14px 18px", borderTop: "1px solid var(--border-2)", display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button onClick={handleSaveComposeDraft} disabled={savingComposeDraft || !composeTo || !composeBody}
                style={{ background: "var(--bg)", border: "1px solid var(--border-2)", borderRadius: 6, padding: "7px 14px", fontSize: 11, color: "var(--muted)", cursor: "pointer", opacity: savingComposeDraft || !composeTo || !composeBody ? 0.5 : 1 }}>
                {savingComposeDraft ? "Saving..." : "Save Draft"}
              </button>
              <button onClick={handleSendCompose} disabled={sendingCompose || !composeTo || !composeBody}
                style={{ background: "var(--accent)", color: "#fff", border: "none", borderRadius: 6, padding: "7px 18px", fontSize: 11, fontWeight: 600, cursor: "pointer", opacity: sendingCompose || !composeTo || !composeBody ? 0.5 : 1 }}>
                {sendingCompose ? "Sending..." : "Send"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
