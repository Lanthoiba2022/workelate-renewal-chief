import type { Prepared } from "@/lib/types";

function Draft({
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
    <article className="rounded-md border border-dashed border-slate-300">
      <div className="flex items-center justify-between gap-2 border-b border-dashed border-slate-300 px-4 py-2">
        <h3 className="text-sm font-medium text-ink">{kind}</h3>
        <span className="text-xs font-medium text-ink-muted">Draft · not sent</span>
      </div>
      <dl className="grid grid-cols-[4rem_1fr] gap-x-2 gap-y-1 px-4 pt-3 text-sm">
        <dt className="text-ink-muted">To</dt>
        <dd className="font-mono text-[0.8125rem] break-all text-ink">{to}</dd>
        <dt className="text-ink-muted">Subject</dt>
        <dd className="break-words text-ink">{subject}</dd>
        <dt className="text-ink-muted">Status</dt>
        <dd className="text-ink-soft">{status}</dd>
      </dl>
      <pre className="m-4 mt-3 overflow-x-auto rounded bg-slate-50 p-3 font-sans text-sm leading-relaxed whitespace-pre-wrap text-ink-soft">
        {body}
      </pre>
    </article>
  );
}

/** The internal reminder and the supplier draft, prepared for a person to review. */
export function PreparedDrafts({ prepared }: { prepared: Prepared }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-ink-muted">{prepared.note}</p>
      <div className="grid gap-4 lg:grid-cols-2">
        <Draft
          kind="Internal reminder"
          to={prepared.reminder.to}
          subject={prepared.reminder.subject}
          body={prepared.reminder.body}
          status={prepared.reminder.status}
        />
        {prepared.supplier_draft ? (
          <Draft
            kind="Supplier request (capacity only)"
            to={prepared.supplier_draft.to}
            subject={prepared.supplier_draft.subject}
            body={prepared.supplier_draft.body}
            status={prepared.supplier_draft.status}
          />
        ) : (
          <article className="rounded-md border border-dashed border-slate-300 p-4">
            <h3 className="text-sm font-medium text-ink">Supplier request</h3>
            <p className="mt-2 text-sm text-ink-soft">
              {prepared.supplier_draft_withheld
                ? `Withheld: ${prepared.supplier_draft_withheld}`
                : "No supplier draft was prepared for this step."}
            </p>
          </article>
        )}
      </div>
    </div>
  );
}
