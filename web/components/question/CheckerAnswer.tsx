import type { CheckerAnswer as Answer } from "@/lib/types";

import { CopyButton } from "../CopyButton";

/** The five checker groups exactly as the engine printed them. */
export function CheckerAnswer({ answer }: { answer: Answer }) {
  const text = JSON.stringify(answer, null, 2);
  return (
    <div>
      <div className="mb-2 flex justify-end">
        <CopyButton value={text} label="Copy checker answer" />
      </div>
      <pre className="max-h-[32rem] overflow-auto rounded-md bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100">
        {text}
      </pre>
    </div>
  );
}
