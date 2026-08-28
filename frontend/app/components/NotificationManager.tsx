"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import InputRequestModal from "./InputRequestModal";

type InputField = { field_name: string; question: string; kb_key: string };

type PendingRequest = {
  fields: InputField[];
  conversation_id: string;
  message_id: string;
};

type CaptchaAlert = {
  instruction: string;
  captcha_type: string;
  conversation_id: string;
};

const API = "http://127.0.0.1:8000";

export default function NotificationManager() {
  const [pending, setPending] = useState<PendingRequest | null>(null);
  const [captcha, setCaptcha] = useState<CaptchaAlert | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const esRef = useRef<EventSource | null>(null);
  const router = useRouter();

  useEffect(() => {
    // Request OS notification permission once
    if (typeof window !== "undefined" && "Notification" in window) {
      if (Notification.permission === "default") {
        Notification.requestPermission();
      }
    }

    function connect() {
      if (esRef.current) esRef.current.close();

      const es = new EventSource(`${API}/api/events`);
      esRef.current = es;

      es.onmessage = (e) => {
        try {
          const data = JSON.parse(e.data);
          if (data.type === "captcha") {
            setCaptcha({ instruction: data.instruction, captcha_type: data.captcha_type, conversation_id: data.conversation_id });
            return;
          }

          if (data.type !== "needs_input") return;

          setPending({
            fields: data.fields,
            conversation_id: data.conversation_id,
            message_id: data.message_id,
          });

          // Show OS notification — appears above EVERYTHING, even other apps
          if (typeof window !== "undefined" && "Notification" in window && Notification.permission === "granted") {
            const fieldNames = data.fields.map((f: InputField) => f.field_name).join(", ");
            const notif = new Notification("Web Control needs your input", {
              body: `Agent is waiting for: ${fieldNames}`,
              icon: "/favicon.ico",
              requireInteraction: true, // stays visible until user interacts
              tag: "webcontrol-input",  // replaces previous notification if any
            });
            notif.onclick = () => {
              window.focus();
              notif.close();
            };
          }
        } catch {
          // ignore parse errors from keepalive comments
        }
      };

      es.onerror = () => {
        es.close();
        // Reconnect after 3 seconds
        setTimeout(connect, 3000);
      };
    }

    connect();

    return () => {
      esRef.current?.close();
    };
  }, []);

  async function handleSubmit(answers: Record<string, string>) {
    if (!pending) return;
    setSubmitting(true);

    // 1. Save all answered fields to knowledge base
    for (const field of pending.fields) {
      const val = answers[field.kb_key];
      if (val?.trim()) {
        await fetch(`${API}/api/knowledge/entry`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ key: field.kb_key, value: val.trim() }),
        }).catch(() => {});
      }
    }

    // 2. Send continue message to the conversation
    const answered = pending.fields
      .map(f => `${f.field_name}: ${answers[f.kb_key] ?? "(skipped)"}`)
      .join(", ");

    await fetch(`${API}/api/conversations/${pending.conversation_id}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        content: `I have provided the missing information — please continue filling the form. ${answered}`,
      }),
    }).catch(() => {});

    setSubmitting(false);
    setPending(null);

    // 3. Navigate to the conversation so user can see the result
    router.push(`/chat/${pending.conversation_id}`);
  }

  function handleDismiss() {
    setPending(null);
  }

  return (
    <>
      {/* CAPTCHA banner — fixed at top of screen */}
      {captcha && (
        <div className="fixed top-0 left-0 right-0 z-50 flex items-center justify-between gap-4 px-5 py-3 shadow-lg"
          style={{ background: "#1a1a1a", color: "#fff" }}>
          <div className="flex items-center gap-3 flex-1 min-w-0">
            <span className="text-xl flex-shrink-0">🔒</span>
            <div className="min-w-0">
              <p className="text-sm font-semibold">{captcha.captcha_type} detected — solve it in Chrome</p>
              <p className="text-xs opacity-70 truncate">{captcha.instruction}</p>
            </div>
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            <button
              onClick={async () => {
                if (!captcha.conversation_id) { setCaptcha(null); return; }
                setCaptcha(null);
                await fetch(`${API}/api/conversations/${captcha.conversation_id}/messages`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ content: "I have solved the CAPTCHA and submitted the form. Please check the result and continue." }),
                }).catch(() => {});
                router.push(`/chat/${captcha.conversation_id}`);
              }}
              className="text-xs font-semibold px-3 py-1.5 rounded flex items-center gap-1"
              style={{ background: "#4ade80", color: "#000" }}>
              ✓ CAPTCHA Solved — Continue
            </button>
            <button onClick={() => setCaptcha(null)}
              className="text-xs opacity-40 hover:opacity-80 px-2 py-1 rounded"
              style={{ border: "1px solid rgba(255,255,255,0.2)" }}>
              Dismiss
            </button>
          </div>
        </div>
      )}

      {/* Input request modal */}
      {pending && (
        <InputRequestModal
          fields={pending.fields}
          onSubmit={handleSubmit}
          onDismiss={handleDismiss}
          submitting={submitting}
        />
      )}
    </>
  );
}
