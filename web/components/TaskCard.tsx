import Link from "next/link";

import type { DatasetSize, TaskListing } from "@/lib/types";

import { FollowupChip } from "./StatusChips";

/** One renewal task and the questions asked about it, in time order. */
export function TaskCard({
  size,
  listing,
  startQuestion,
  highlight,
}: {
  size: DatasetSize;
  listing: TaskListing;
  startQuestion: string | null;
  highlight?: string;
}) {
  const headingId = `task-${listing.task}`;
  return (
    <section aria-labelledby={headingId} className="panel">
      <div className="flex flex-wrap items-baseline justify-between gap-3 px-5 pt-4 pb-2">
        <h3 id={headingId} className="text-sm font-semibold text-ink">
          {listing.title || "Renewal task"}
          <span className="ml-2 font-mono text-xs font-normal text-ink-muted">{listing.task}</span>
        </h3>
        <Link href={`/${size}/replay/${listing.task}`} className="link text-xs">
          Replay →
        </Link>
      </div>

      <ul className="divide-y divide-line">
        {listing.questions.map((question) => {
          const isStart = question.id === startQuestion;
          const isMatch = Boolean(highlight) && question.id.toLowerCase().includes(highlight ?? "");
          return (
            <li key={question.id}>
              <Link
                href={`/${size}/q/${question.id}`}
                className={`grid grid-cols-[4.5rem_1fr_auto] items-center gap-x-4 px-5 py-2.5 text-sm transition-colors duration-150 hover:bg-slate-50 sm:grid-cols-[4.5rem_9rem_1fr_auto] ${
                  isMatch ? "bg-amber-50" : ""
                }`}
              >
                <span className="text-ink tabular-nums">{question.clock}</span>
                <span className="hidden truncate text-ink-soft sm:block">
                  {question.viewerName ?? <code className="font-mono text-xs">{question.viewer}</code>}
                </span>
                <span className="min-w-0 truncate text-ink" title={question.text}>
                  {isStart ? <span className="mr-2 font-medium text-brand">Start here</span> : null}
                  {question.text}
                  {highlight ? (
                    <span className="ml-2 font-mono text-xs text-ink-muted">{question.id}</span>
                  ) : null}
                </span>
                <FollowupChip state={question.followupState} refused={question.refused} />
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
