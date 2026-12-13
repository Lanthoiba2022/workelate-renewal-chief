import Link from "next/link";

import type { DatasetSize, TaskListing } from "@/lib/types";

import { FollowupChip } from "./StatusChips";
import { Badge } from "./ui";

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
    <section
      aria-labelledby={headingId}
      className={`panel overflow-hidden ${listing.opening ? "ring-2 ring-brand" : ""}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-slate-50 px-4 py-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {listing.opening ? <Badge tone="brand">★ Start here</Badge> : null}
          <h3 id={headingId} className="text-sm font-semibold text-ink">
            {listing.title || "Renewal task"}
          </h3>
          <code className="record-id">{listing.task}</code>
          <span className="text-xs text-ink-muted">
            {listing.questions.length} question{listing.questions.length === 1 ? "" : "s"}
          </span>
        </div>
        <Link
          href={`/${size}/replay/${listing.task}`}
          className="rounded-md px-2 py-1 text-xs font-semibold text-brand hover:bg-brand-tint"
        >
          Replay the clock →
        </Link>
      </div>

      <table className="w-full table-fixed text-left text-sm">
        <caption className="sr-only">Questions about task {listing.task}</caption>
        <thead className="text-xs text-ink-muted">
          <tr>
            <th scope="col" className="w-24 px-4 py-2 font-medium">
              India time
            </th>
            <th scope="col" className="w-40 px-2 py-2 font-medium">
              Asked by
            </th>
            <th scope="col" className="px-2 py-2 font-medium">
              Question
            </th>
            <th scope="col" className="w-32 px-2 py-2 font-medium">
              Follow-up
            </th>
            <th scope="col" className="w-36 px-4 py-2 font-medium">
              <span className="sr-only">Open</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {listing.questions.map((question) => {
            const isStart = question.id === startQuestion;
            const isMatch = Boolean(highlight) && question.id.toLowerCase().includes(highlight ?? "");
            return (
              <tr
                key={question.id}
                className={isStart ? "bg-brand-tint/60" : isMatch ? "bg-amber-50" : undefined}
              >
                <td className="px-4 py-2 font-mono text-[0.8125rem] whitespace-nowrap text-ink">
                  {question.clock}
                </td>
                <td className="px-2 py-2">
                  {question.viewerName ? (
                    <span className="font-medium text-ink">{question.viewerName}</span>
                  ) : (
                    <code className="record-id" title="Viewer id">
                      {question.viewer}
                    </code>
                  )}
                </td>
                <td className="max-w-0 px-2 py-2">
                  <p className="truncate text-ink-soft" title={question.text}>
                    {question.text}
                  </p>
                </td>
                <td className="px-2 py-2">
                  <FollowupChip state={question.followupState} refused={question.refused} />
                </td>
                <td className="px-4 py-2 text-right whitespace-nowrap">
                  <Link
                    href={`/${size}/q/${question.id}`}
                    className="inline-flex items-center gap-1 rounded-md px-2 py-1 font-mono text-xs font-semibold text-brand hover:bg-brand-tint"
                    aria-label={`Open question ${question.id} at ${question.clock}`}
                  >
                    {isStart ? <span className="font-sans">Start →</span> : null}
                    {question.id}
                  </Link>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
