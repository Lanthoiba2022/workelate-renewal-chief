import Link from "next/link";

import type { DatasetSize, ExplainRefusal } from "@/lib/types";

/** A viewer without a current grant sees this and nothing about the task. */
export function RefusalCard({ size, data }: { size: DatasetSize; data: ExplainRefusal }) {
  return (
    <div className="mx-auto max-w-xl space-y-4">
      <Link href={`/${size}`} className="link text-sm">
        ← All questions
      </Link>
      <section aria-labelledby="refusal-heading" className="panel p-6">
        <p className="text-xs font-medium text-ink-muted">
          Question <code className="font-mono">{data.question.id}</code> · {data.question.asked.text}
        </p>
        <h1 id="refusal-heading" className="mt-1 text-xl font-semibold text-ink">
          Access refused
        </h1>
        <p className="mt-2 text-[0.9375rem] text-ink-soft">{data.message}</p>
        <p className="mt-3 text-xs text-ink-muted">
          Without a current access grant for the room, no part of the answer is shown.
        </p>
      </section>
    </div>
  );
}
