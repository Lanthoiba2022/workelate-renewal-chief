import Link from "next/link";

import { minutesText } from "@/lib/format";
import type { DatasetSize, ExplainGranted } from "@/lib/types";

import { CopyButton } from "../CopyButton";

/**
 * Where the supplier cut-off stands at the question's instant. The case is a
 * fixed moment, so this never reads the real time.
 */
function cutoffText(minutes: number | null, cutoff: string | null): { text: string; passed: boolean } | null {
  if (minutes === null || cutoff === null) return null;
  if (minutes <= 0) return { text: `Cut-off ${cutoff} passed ${minutesText(minutes)} ago`, passed: true };
  return { text: `${minutesText(minutes)} to the ${cutoff} cut-off`, passed: false };
}

export function QuestionHeader({ size, data }: { size: DatasetSize; data: ExplainGranted }) {
  const { question } = data;
  const cutoff = cutoffText(question.minutes_to_cutoff, question.cutoff?.text ?? null);
  return (
    <header className="space-y-3">
      <Link href={`/${size}`} className="link text-sm">
        ← All questions
      </Link>
      <p className="text-sm text-ink-muted">
        <span className="font-medium text-ink">{question.asked_by?.name || "Someone"}</span> asked at{" "}
        <span className="font-medium text-ink">{question.asked.text}</span> · {question.asked.day}
        {cutoff ? (
          <>
            {" · "}
            <span className={cutoff.passed ? "font-medium text-red-700" : "font-medium text-ink"}>
              {cutoff.text}
            </span>
          </>
        ) : null}
      </p>
      <h1 className="max-w-3xl text-2xl leading-snug font-semibold tracking-tight text-ink">
        “{question.text}”
      </h1>
      <p className="flex flex-wrap items-center gap-x-1 text-xs text-ink-muted">
        {question.task.title || "Renewal task"} · question <code className="font-mono">{question.id}</code>
        <CopyButton value={question.id} />
      </p>
    </header>
  );
}
