"use client";

import { useEffect, useState } from "react";

type Status = "idle" | "copied" | "failed";

/** Copies a record id to the clipboard and says so to screen readers. */
export function CopyButton({ value, label }: { value: string; label?: string }) {
  const [status, setStatus] = useState<Status>("idle");

  useEffect(() => {
    if (status === "idle") return;
    const timer = window.setTimeout(() => setStatus("idle"), 1600);
    return () => window.clearTimeout(timer);
  }, [status]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setStatus("copied");
    } catch {
      setStatus("failed");
    }
  }

  const text = status === "copied" ? "Copied" : status === "failed" ? "Copy failed" : "Copy";

  return (
    <button
      type="button"
      onClick={copy}
      className="inline-flex h-6 items-center rounded px-1 text-[0.6875rem] font-medium text-ink-muted hover:bg-slate-100 hover:text-ink"
      aria-label={label ?? (value.length <= 32 ? `Copy ${value}` : "Copy")}
    >
      <span aria-hidden="true">{status === "copied" ? "✓" : "⧉"}</span>
      <span className="sr-only" aria-live="polite">
        {status === "idle" ? "" : text}
      </span>
      {status === "idle" ? null : (
        <span aria-hidden="true" className="ml-1">
          {text}
        </span>
      )}
    </button>
  );
}
