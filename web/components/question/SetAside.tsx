import { TABLE_LABELS, label } from "@/lib/format";
import type { SetAside, TemptingMistake } from "@/lib/types";

import { RecordId } from "../ui";

/** The one record most likely to mislead, and why it is not counted. */
export function TemptingMistakeNote({ mistake }: { mistake: TemptingMistake }) {
  return (
    <section aria-labelledby="mistake-heading" className="panel border-l-4 border-l-amber-500 p-5">
      <p className="text-xs font-medium text-ink-muted">Not counted, on purpose</p>
      <h2 id="mistake-heading" className="mt-1 text-base font-semibold text-ink">
        {mistake.if_counted}
      </h2>
      <p className="mt-2 text-sm leading-relaxed text-ink-soft">{mistake.why_tempting}</p>
      <p className="mt-2 text-sm text-ink">
        <span className="font-medium">Why it does not count:</span> {mistake.why_set_aside}.
      </p>
      <p className="mt-2 flex items-center gap-2 text-xs text-ink-muted">
        {label(TABLE_LABELS, mistake.table)}
        <RecordId id={mistake.record_id} />
      </p>
    </section>
  );
}

/** Records that look relevant but were rejected, grouped by kind and reason. */
export function SetAsideList({ setAside }: { setAside: SetAside }) {
  const mistake = setAside.tempting_mistake;
  return (
    <div className="space-y-5">
      {setAside.groups.map((group) => (
        <div key={group.key}>
          <h3 className="flex items-baseline justify-between gap-3 text-sm font-medium text-ink">
            {group.title}
            <span className="text-xs font-normal text-ink-muted">
              {group.total} · {label(TABLE_LABELS, group.table)}
            </span>
          </h3>
          <ul className="mt-2 space-y-3">
            {group.reasons.map((reason, index) => (
              <li key={`${reason.reason}-${index}`}>
                <p className="text-sm text-ink-soft">
                  {reason.reason} <span className="text-ink-muted">· {reason.count}</span>
                </p>
                <ul className="mt-1 space-y-0.5 pl-3">
                  {reason.records.map((record, index) => (
                    <li key={`${record.record_id}-${index}`} className="flex flex-wrap items-center gap-x-2 text-xs text-ink-muted">
                      <code
                        className={`font-mono ${
                          mistake?.record_id === record.record_id ? "rounded bg-amber-100 px-1 text-amber-950" : "text-ink-soft"
                        }`}
                      >
                        {record.record_id}
                      </code>
                      {record.detail ? <span>{record.detail}</span> : null}
                    </li>
                  ))}
                  {reason.count > reason.records.length ? (
                    <li className="text-xs text-ink-muted">and {reason.count - reason.records.length} more</li>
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
        </div>
      ))}
    </div>
  );
}
