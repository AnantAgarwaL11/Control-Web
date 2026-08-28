type Screenshot = {
  step: number;
  tool: string;
  data: string;
  mime_type: string;
};

export default function ScreenshotInline({ screenshot, index }: { screenshot: Screenshot; index: number }) {
  const mime = screenshot.mime_type || "image/png";
  return (
    <div className="mt-2 rounded-xl overflow-hidden max-w-sm"
      style={{ border: "1px solid var(--border)" }}>
      <img
        src={`data:${mime};base64,${screenshot.data}`}
        alt={`Screenshot ${index + 1}`}
        className="w-full h-auto object-contain"
        style={{ background: "var(--bg)", maxHeight: 300 }}
      />
      <div className="flex items-center justify-between px-3 py-1.5"
        style={{ background: "var(--surface)", borderTop: "1px solid var(--border)" }}>
        <span className="text-xs" style={{ color: "var(--muted)" }}>
          Step {screenshot.step} · <code className="font-mono">{screenshot.tool}</code>
        </span>
        <a href={`data:${mime};base64,${screenshot.data}`}
          download={`screenshot-step${screenshot.step}.png`}
          className="text-xs font-medium hover:underline"
          style={{ color: "var(--accent)" }}>
          Download
        </a>
      </div>
    </div>
  );
}
