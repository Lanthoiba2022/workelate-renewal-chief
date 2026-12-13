import { SECTION_LABELS, TABLE_LABELS, label } from "@/lib/format";
import type { EvidenceItem } from "@/lib/types";

import { RecordId, SectionHeading } from "../ui";

/** Each claim and the record it rests on. */
export function EvidencePanel({ evidence }: { evidence: EvidenceItem[] }) {
  return (
    <section aria-labelledby="evidence-heading" className="panel p-5">
      <SectionHeading id="evidence-heading" eyebrow="Supporting records" title="Evidence">
        <span className="text-xs text-ink-muted">
          {evidence.length} record{evidence.length === 1 ? "" : "s"} used
        </span>
      </SectionHeading>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Claims and the records behind them</caption>
          <thead className="border-b border-line text-xs text-ink-muted">
            <tr>
              <th scope="col" className="w-28 py-2 pr-3 font-medium">
                About
              </th>
              <th scope="col" className="py-2 pr-3 font-medium">
                Claim
              </th>
              <th scope="col" className="w-64 py-2 font-medium">
                Record
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {evidence.map((item, index) => (
              <tr key={`${item.record_id}-${index}`} className="align-top">
                <td className="py-2 pr-3 text-xs font-semibold text-ink-muted">
                  {label(SECTION_LABELS, item.section)}
                </td>
                <td className="py-2 pr-3 text-ink-soft">{item.claim}</td>
                <td className="py-2">
                  <span className="mr-2 inline-block rounded bg-slate-100 px-1.5 py-0.5 text-[0.6875rem] font-semibold text-ink-soft">
                    {label(TABLE_LABELS, item.table)}
                  </span>
                  <RecordId id={item.record_id} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
