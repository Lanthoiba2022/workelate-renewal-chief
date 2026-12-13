import type { CheckerAnswer as Answer } from "@/lib/types";

import { CopyButton } from "../CopyButton";

/** The five checker groups exactly as the engine printed them. */
export function CheckerAnswer({ answer }: { answer: Answer }) {
  const text = JSON.stringify(answer, null, 2);
  return (
    <details className="panel group">
      <summary className="flex items-center justify-between gap-3 px-5 py-3.5">
        <span className="flex items-center gap-2">
          <span aria-hidden="true" className="chevron text-ink-muted">
            ▸
          </span>
          <span className="text-base font-semibold text-ink">Checker answer</span>
          <span className="text-xs text-ink-muted">
            the five groups: {Object.keys(answer).join(", ")}
          </span>
        </span>
      </summary>
      <div className="border-t border-line px-5 py-4">
        <div className="mb-2 flex justify-end">
          <CopyButton value={text} label="Copy checker answer" />
        </div>
        <pre className="max-h-[32rem] overflow-auto rounded-lg bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100">
          {text}
        </pre>
      </div>
    </details>
  );
}
