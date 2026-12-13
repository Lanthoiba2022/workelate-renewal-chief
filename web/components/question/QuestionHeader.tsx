import Link from "next/link";

import { minutesText } from "@/lib/format";
import type { DatasetSize, ExplainGranted } from "@/lib/types";

import { RecordId } from "../ui";

/**
 * The case clock. The case is a fixed moment, so this never reads the real
 * time: it shows the minutes the engine computed for the question's instant.
 */
function CutoffClock({
  minutes,
  cutoff,
  asked,
}: {
  minutes: number | null;
  cutoff: string | null;
  asked: string;
}) {
  if (minutes === null || cutoff === null) {
    return (
      <div className="rounded-xl bg-slate-800 p-4 text-white">
        <p className="text-xs font-semibold tracking-wider text-slate-300 uppercase">Supplier cut-off</p>
        <p className="mt-1 text-lg font-semibold">Not known</p>
      </div>
    );
  }
  const passed = minutes <= 0;
  const urgent = !passed && minutes <= 30;
  const hours = Math.floor(Math.abs(minutes) / 60);
  const rest = Math.abs(minutes) % 60;
  const digits = `${String(hours).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
  return (
    <div
      className={`rounded-xl p-4 text-white shadow-inner ${
        passed ? "bg-red-900" : urgent ? "bg-amber-800" : "bg-slate-800"
      }`}
      role="timer"
      aria-label={
        passed
          ? `Supplier cut-off at ${cutoff} passed ${minutesText(minutes)} before this question`
          : `${minutesText(minutes)} to the supplier cut-off at ${cutoff}`
      }
    >
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs font-semibold tracking-wider text-white/80 uppercase">
          {passed ? "Cut-off passed" : "To supplier cut-off"}
        </p>
        <span className="flex items-center gap-1.5 text-[0.6875rem] text-white/80">
          <span aria-hidden="true" className="h-2 w-2 rounded-full bg-red-400 motion-safe:animate-pulse" />
          Case clock {asked}
        </span>
      </div>
      <p className="mt-1 font-mono text-4xl font-bold tracking-tight tabular-nums" aria-hidden="true">
        {passed ? "−" : ""}
        {digits}
      </p>
      <p className="mt-1 text-sm text-white/90">
        {passed
          ? `${cutoff} cut-off passed ${minutesText(minutes)} ago`
          : `${minutesText(minutes)} left · cut-off ${cutoff} India time`}
      </p>
    </div>
  );
}

export function QuestionHeader({ size, data }: { size: DatasetSize; data: ExplainGranted }) {
  const { question } = data;
  return (
    <header className="grid gap-4 lg:grid-cols-[1fr_auto]">
      <div className="panel p-5">
        <nav aria-label="Breadcrumb" className="text-xs text-ink-muted">
          <ol className="flex flex-wrap items-center gap-1">
            <li>
              <Link href={`/${size}`} className="font-medium text-brand hover:underline">
                Overview
              </Link>
            </li>
            <li aria-hidden="true">/</li>
            <li>
              <Link
                href={`/${size}/replay/${question.task.id}`}
                className="font-medium text-brand hover:underline"
              >
                {question.task.title || "Renewal task"}
              </Link>
            </li>
            <li aria-hidden="true">/</li>
            <li aria-current="page" className="font-mono">
              {question.id}
            </li>
          </ol>
        </nav>
        <h1 className="mt-2 text-xl leading-snug font-semibold text-ink sm:text-2xl">
          “{question.text}”
        </h1>
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-2 text-sm">
          <div>
            <dt className="kv-label">Asked by</dt>
            <dd className="font-medium text-ink">{question.asked_by?.name || "Not known"}</dd>
          </div>
          <div>
            <dt className="kv-label">India time</dt>
            <dd className="text-ink">
              <span className="font-medium">{question.asked.text}</span> · {question.asked.day}
            </dd>
          </div>
          <div>
            <dt className="kv-label">Task</dt>
            <dd>
              <RecordId id={question.task.id} />
            </dd>
          </div>
          <div>
            <dt className="kv-label">Question</dt>
            <dd>
              <RecordId id={question.id} />
            </dd>
          </div>
        </dl>
      </div>
      <div className="lg:w-80">
        <CutoffClock
          minutes={question.minutes_to_cutoff}
          cutoff={question.cutoff?.text ?? null}
          asked={question.asked.text}
        />
      </div>
    </header>
  );
}
