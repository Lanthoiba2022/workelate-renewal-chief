import { TABLE_LABELS, label } from "@/lib/format";
import type { SetAside } from "@/lib/types";

import { Badge, RecordId, SectionHeading } from "../ui";

/** Records that look relevant but were rejected, the most tempting one first. */
export function SetAsidePanel({ setAside }: { setAside: SetAside }) {
  const mistake = setAside.tempting_mistake;
  return (
    <section aria-labelledby="aside-heading" className="panel p-5">
      <SectionHeading id="aside-heading" eyebrow="Rejected with reasons" title="Evidence set aside">
        <span className="text-xs text-ink-muted">{setAside.total} records set aside</span>
      </SectionHeading>

      {mistake ? (
        <div className="mb-5 rounded-xl border-2 border-amber-400 bg-amber-50 p-4" role="note" aria-labelledby="mistake-heading">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="warn">
              <span aria-hidden="true">⚠</span> The tempting mistake
            </Badge>
            <span className="text-xs font-semibold text-amber-900">{label(TABLE_LABELS, mistake.table)}</span>
            <RecordId id={mistake.record_id} />
          </div>
          <h3 id="mistake-heading" className="mt-2 text-base font-semibold text-amber-950">
            {mistake.if_counted}
          </h3>
          <dl className="mt-2 grid gap-3 md:grid-cols-2">
            <div>
              <dt className="text-xs font-semibold text-amber-900">Why it is tempting</dt>
              <dd className="mt-0.5 text-sm text-amber-950">{mistake.why_tempting}</dd>
            </div>
            <div>
              <dt className="text-xs font-semibold text-amber-900">Why it is set aside</dt>
              <dd className="mt-0.5 text-sm font-semibold text-amber-950">{mistake.why_set_aside}</dd>
            </div>
          </dl>
        </div>
      ) : null}

      <div className="divide-y divide-line rounded-lg ring-1 ring-line">
        {setAside.groups.map((group) => (
          <details key={group.key} className="group">
            <summary className="flex items-center justify-between gap-3 px-4 py-2.5 hover:bg-slate-50">
              <span className="flex items-center gap-2 text-sm font-medium text-ink">
                <span aria-hidden="true" className="chevron text-ink-muted">
                  ▸
                </span>
                {group.title}
              </span>
              <span className="flex items-center gap-2">
                <span className="text-xs text-ink-muted">{label(TABLE_LABELS, group.table)}</span>
                <Badge>{group.total}</Badge>
              </span>
            </summary>
            <ul className="space-y-3 px-4 pt-1 pb-4 pl-10">
              {group.reasons.map((reason, index) => (
                <li key={`${reason.reason}-${index}`}>
                  <p className="text-sm font-medium text-ink">
                    {reason.reason} <span className="font-normal text-ink-muted">· {reason.count}</span>
                  </p>
                  <ul className="mt-1 space-y-0.5">
                    {reason.records.map((record, index) => (
                      <li key={`${record.record_id}-${index}`} className="flex flex-wrap items-center gap-x-2 text-sm text-ink-soft">
                        <code
                          className={`record-id ${
                            mistake?.record_id === record.record_id ? "rounded bg-amber-100 px-1 font-semibold text-amber-950" : ""
                          }`}
                        >
                          {record.record_id}
                        </code>
                        {record.detail ? <span>{record.detail}</span> : null}
                      </li>
                    ))}
                    {reason.count > reason.records.length ? (
                      <li className="text-xs text-ink-muted">
                        and {reason.count - reason.records.length} more
                      </li>
                    ) : null}
                  </ul>
                </li>
              ))}
              {group.more_reasons > 0 ? (
                <li className="text-xs text-ink-muted">
                  {group.more_reasons} more reason{group.more_reasons === 1 ? "" : "s"} not listed
                </li>
              ) : null}
            </ul>
          </details>
        ))}
      </div>
    </section>
  );
}
