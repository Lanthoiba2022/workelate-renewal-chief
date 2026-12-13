import Link from "next/link";

import type { DatasetSize, ExplainRefusal } from "@/lib/types";

/** A viewer without a current grant sees this and nothing about the task. */
export function RefusalCard({ size, data }: { size: DatasetSize; data: ExplainRefusal }) {
  return (
    <div className="mx-auto max-w-2xl space-y-4 py-6">
      <nav aria-label="Breadcrumb" className="text-xs text-ink-muted">
        <Link href={`/${size}`} className="font-medium text-brand hover:underline">
          ← Overview
        </Link>
      </nav>
      <section aria-labelledby="refusal-heading" className="panel overflow-hidden">
        <div className="flex items-center gap-3 border-b border-line bg-slate-800 px-5 py-4 text-white">
          <span aria-hidden="true" className="grid h-10 w-10 place-items-center rounded-full bg-white/15 text-xl">
            ⊘
          </span>
          <div>
            <p className="text-xs font-semibold tracking-wider text-slate-300 uppercase">Access refused</p>
            <h1 id="refusal-heading" className="text-xl font-bold">
              Nothing can be shown
            </h1>
          </div>
        </div>
        <div className="space-y-3 p-5">
          <p className="text-[0.9375rem] text-ink">{data.message}</p>
          <dl className="grid grid-cols-2 gap-3 text-sm">
            <div>
              <dt className="kv-label">Question</dt>
              <dd className="font-mono text-[0.8125rem]">{data.question.id}</dd>
            </div>
            <div>
              <dt className="kv-label">Asked</dt>
              <dd>{data.question.asked.text}</dd>
            </div>
          </dl>
          <p className="text-xs text-ink-muted">
            Without a current access grant for the room, no part of the answer is revealed.
          </p>
        </div>
      </section>
    </div>
  );
}
