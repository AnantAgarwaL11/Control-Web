"use client";
import { useState } from "react";

type TraceItem = {
  step: number;
  kind: string;
  name?: string;
  input?: unknown;
  text?: string;
  is_error?: boolean;
  summary?: string;
};

const KIND_STYLE: Record<string, { badge: string; row: string }> = {
  tool_use:       { badge: "bg-blue-100 text-blue-700",   row: "border-blue-100 bg-blue-50" },
  tool_result:    { badge: "bg-green-100 text-green-700", row: "border-green-100 bg-green-50" },
  assistant_text: { badge: "bg-gray-100 text-gray-600",   row: "border-gray-100 bg-gray-50" },
};

function TraceRow({ item }: { item: TraceItem }) {
  const [open, setOpen] = useState(false);
  const cfg = (item.is_error
    ? { badge: "bg-red-100 text-red-700", row: "border-red-100 bg-red-50" }
    : KIND_STYLE[item.kind]) ?? KIND_STYLE.assistant_text;
  const hasDetail = item.input !== undefined || item.summary || item.text;

  return (
    <div className={`border rounded-lg overflow-hidden text-xs ${cfg.row}`}>
      <button onClick={() => hasDetail && setOpen(o => !o)}
        className={`w-full px-3 py-2 flex items-center gap-2 text-left ${hasDetail ? "cursor-pointer" : "cursor-default"}`}>
        <span className="font-mono opacity-50">#{item.step}</span>
        <span className={`px-1.5 py-0.5 rounded text-xs font-semibold ${cfg.badge}`}>
          {item.kind.replace(/_/g, " ")}
        </span>
        {item.name && <code className="font-mono">{item.name}</code>}
        {item.text && item.kind === "assistant_text" && (
          <span className="truncate flex-1 opacity-60">{item.text}</span>
        )}
        {hasDetail && <span className="ml-auto opacity-40">{open ? "▲" : "▼"}</span>}
      </button>
      {open && hasDetail && (
        <div className="px-3 pb-2 pt-1 border-t border-current border-opacity-10">
          {item.input !== undefined && (
            <pre className="text-xs overflow-auto max-h-28 whitespace-pre-wrap opacity-80">
              {JSON.stringify(item.input, null, 2)}
            </pre>
          )}
          {item.summary && <p className="text-xs whitespace-pre-wrap opacity-80 mt-1">{item.summary}</p>}
          {item.text && item.kind === "assistant_text" && (
            <p className="text-xs opacity-80 mt-1">{item.text}</p>
          )}
        </div>
      )}
    </div>
  );
}

export default function TraceCollapsible({ trace, tokens }: { trace: TraceItem[]; tokens?: { input: number; output: number; total: number } }) {
  const [open, setOpen] = useState(false);
  if (!trace.length) return null;

  return (
    <div className="mt-2">
      <button onClick={() => setOpen(o => !o)}
        className="text-xs flex items-center gap-2"
        style={{ color: "var(--muted)" }}>
        <span className="px-2 py-0.5 rounded-full text-xs"
          style={{ background: "var(--border-2)", color: "var(--muted)" }}>
          {open ? "▲ Hide" : "▼ Show"} trace ({trace.length} steps)
        </span>
        {tokens && (
          <span style={{ color: "var(--muted)" }}>
            · {tokens.total.toLocaleString()} tokens
          </span>
        )}
      </button>
      {open && (
        <div className="mt-2 space-y-1">
          {trace.map((item, i) => <TraceRow key={i} item={item} />)}
        </div>
      )}
    </div>
  );
}
