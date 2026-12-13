import { SECTION_LABELS, TABLE_LABELS, label } from "@/lib/format";
import type { EvidenceItem } from "@/lib/types";

import { RecordId } from "../ui";

/** Each claim and the record it rests on. */
export function EvidenceList({ evidence }: { evidence: EvidenceItem[] }) {
  return (
    <ul className="divide-y divide-line">
      {evidence.map((item, index) => (
        <li key={`${item.record_id}-${index}`} className="grid gap-1 py-2.5 sm:grid-cols-[6.5rem_1fr_auto] sm:gap-4">
          <span className="text-xs text-ink-muted">{label(SECTION_LABELS, item.section)}</span>
          <span className="text-sm text-ink-soft">{item.claim}</span>
          <span className="flex items-center gap-2 text-xs text-ink-muted sm:justify-end">
            {label(TABLE_LABELS, item.table)}
            <RecordId id={item.record_id} />
          </span>
        </li>
      ))}
    </ul>
  );
}
