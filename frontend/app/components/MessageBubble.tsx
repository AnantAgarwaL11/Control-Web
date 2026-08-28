import ScheduleCard from "./ScheduleCard";
import ScreenshotInline from "./ScreenshotInline";
import TraceCollapsible from "./TraceCollapsible";

type Screenshot = { step: number; tool: string; data: string; mime_type: string };
type TraceItem = { step: number; kind: string; name?: string; input?: unknown; text?: string; is_error?: boolean; summary?: string };

type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  screenshots?: Screenshot[];
  tokens?: { input: number; output: number; total: number };
  trace?: TraceItem[];
  scheduled_task?: Record<string, unknown> | null;
  created_at?: string;
};

export default function MessageBubble({ message }: { message: Message }) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[70%] px-4 py-2.5 rounded-2xl rounded-tr-sm text-sm leading-relaxed text-white"
          style={{ background: "var(--user-bubble)" }}>
          {message.content}
        </div>
      </div>
    );
  }

  return (
    <div className="flex gap-3 items-start">
      <div className="w-7 h-7 rounded-lg flex items-center justify-center text-xs font-bold text-white flex-shrink-0"
        style={{ background: "var(--fg)", fontFamily: "var(--font-syne)" }}>
        W
      </div>
      <div className="flex-1 min-w-0">
        <div className="inline-block max-w-full px-4 py-3 rounded-2xl rounded-tl-sm text-sm leading-relaxed"
          style={{ background: "var(--surface)", border: "1px solid var(--border)", color: "var(--fg)" }}>
          <p className="whitespace-pre-wrap">{message.content || "…"}</p>
        </div>

        {/* Screenshots */}
        {message.screenshots?.map((ss, i) => (
          <ScreenshotInline key={i} screenshot={ss} index={i} />
        ))}

        {/* Schedule card */}
        {message.scheduled_task && (
          <ScheduleCard task={message.scheduled_task as Parameters<typeof ScheduleCard>[0]["task"]} />
        )}

        {/* Trace */}
        {message.trace && message.trace.length > 0 && (
          <TraceCollapsible trace={message.trace} tokens={message.tokens} />
        )}
      </div>
    </div>
  );
}
