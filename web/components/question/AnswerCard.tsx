import { sentence } from "@/lib/format";
import type { ExplainGranted } from "@/lib/types";

import { Dot, type Tone } from "../ui";

const VERDICT_TONES: Record<string, Tone> = {
  not_reserved: "bad",
  window_missed: "bad",
  reserved: "good",
  unknown: "neutral",
};

const VERDICT_TEXT: Record<string, string> = {
  not_reserved: "text-red-800",
  window_missed: "text-red-800",
  reserved: "text-emerald-800",
};

/**
 * The answer first: where the buses stand, then the one thing to do now and
 * what happens to the reminder. Every sentence is the engine's own.
 */
export function AnswerCard({ data }: { data: ExplainGranted }) {
  const { verdict, next } = data;
  const { reminder } = next;
  const responsible = next.responsible.name || "Not known";
  return (
    <section aria-labelledby="verdict-heading" className="panel">
      <div className="p-6">
        <p className="flex items-center gap-2 text-xs font-medium text-ink-muted">
          <Dot tone={VERDICT_TONES[verdict.status] ?? "neutral"} />
          The buses
        </p>
        <h2
          id="verdict-heading"
          className={`mt-1 text-2xl font-semibold tracking-tight ${VERDICT_TEXT[verdict.status] ?? "text-ink"}`}
        >
          {verdict.headline}
        </h2>
        <p className="mt-2 max-w-3xl text-[0.9375rem] leading-relaxed text-ink-soft">{verdict.summary}</p>
      </div>

      <div className="grid gap-6 border-t border-line p-6 md:grid-cols-[1.4fr_1fr]">
        <div>
          <p className="text-xs font-medium text-ink-muted">Next step</p>
          <p className="mt-1 text-lg font-semibold text-ink">{next.action_label}</p>
          <p className="mt-1 text-sm text-ink">
            {responsible} <span className="text-ink-muted">· {next.responsible.role}</span>
          </p>
          <p className="mt-3 text-sm leading-relaxed text-ink-soft">{next.meaning}</p>
          <p className="mt-2 text-sm text-ink-muted">Why: {next.why}</p>
        </div>
        <div className="md:border-l md:border-line md:pl-6">
          <p className="text-xs font-medium text-ink-muted">Reminder</p>
          <p className="mt-1 text-sm font-medium text-ink">
            {sentence(reminder.label)}
            {reminder.ring ? <span className="font-normal text-ink-soft"> · rings {reminder.ring.text}</span> : null}
          </p>
          {reminder.ledger_owner?.name ? (
            <p className="mt-0.5 text-sm text-ink-soft">For {reminder.ledger_owner.name}</p>
          ) : null}
          {reminder.surface_now ? <p className="mt-0.5 text-sm font-medium text-amber-800">Shown now</p> : null}
          <p className="mt-2 text-sm leading-relaxed text-ink-soft">{reminder.text}</p>
          <p className="mt-2 text-xs text-ink-muted">Simulated: nothing is scheduled or sent.</p>
        </div>
      </div>
    </section>
  );
}
