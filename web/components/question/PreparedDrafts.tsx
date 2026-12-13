import type { Prepared } from "@/lib/types";

import { SectionHeading } from "../ui";

function DraftCard({
  kind,
  to,
  subject,
  body,
  status,
}: {
  kind: string;
  to: string;
  subject: string;
  body: string;
  status: string;
}) {
  return (
    <article className="relative overflow-hidden rounded-xl border-2 border-dashed border-slate-400 bg-white">
      <div className="flex items-center justify-between gap-2 border-b border-dashed border-slate-300 bg-slate-50 px-4 py-2">
        <h3 className="text-sm font-semibold text-ink">{kind}</h3>
        <span className="rounded bg-slate-800 px-2 py-0.5 text-[0.6875rem] font-bold tracking-wider text-white uppercase">
          Draft — not sent
        </span>
      </div>
      <dl className="grid grid-cols-[4.5rem_1fr] gap-x-2 gap-y-1 px-4 pt-3 text-sm">
        <dt className="text-ink-muted">To</dt>
        <dd className="font-mono text-[0.8125rem] break-all text-ink">{to}</dd>
        <dt className="text-ink-muted">Subject</dt>
        <dd className="font-medium break-words text-ink">{subject}</dd>
        <dt className="text-ink-muted">Status</dt>
        <dd className="text-ink-soft">{status}</dd>
      </dl>
      <pre className="m-4 mt-3 overflow-x-auto rounded-lg bg-slate-50 p-3 font-sans text-sm leading-relaxed whitespace-pre-wrap text-ink-soft ring-1 ring-line ring-inset">
        {body}
      </pre>
    </article>
  );
}

/** The internal reminder and the supplier draft, prepared for a person to review. */
export function PreparedPanel({ prepared }: { prepared: Prepared }) {
  return (
    <section aria-labelledby="prepared-heading" className="panel p-5">
      <SectionHeading id="prepared-heading" eyebrow="For a person to review" title="Prepared for review">
        <span className="rounded-full bg-slate-800 px-3 py-1 text-xs font-semibold text-white">
          Simulated: nothing is sent
        </span>
      </SectionHeading>
      <p className="mb-4 text-sm text-ink-muted">{prepared.note}</p>
      <div className="grid gap-4 lg:grid-cols-2">
        <DraftCard
          kind="Internal reminder"
          to={prepared.reminder.to}
          subject={prepared.reminder.subject}
          body={prepared.reminder.body}
          status={prepared.reminder.status}
        />
        {prepared.supplier_draft ? (
          <DraftCard
            kind="Supplier draft (capacity only)"
            to={prepared.supplier_draft.to}
            subject={prepared.supplier_draft.subject}
            body={prepared.supplier_draft.body}
            status={prepared.supplier_draft.status}
          />
        ) : (
          <article className="rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 p-4">
            <h3 className="text-sm font-semibold text-ink">Supplier draft</h3>
            <p className="mt-2 text-sm text-ink-soft">
              {prepared.supplier_draft_withheld
                ? `Withheld: ${prepared.supplier_draft_withheld}`
                : "No supplier draft was prepared for this step."}
            </p>
          </article>
        )}
      </div>
    </section>
  );
}
