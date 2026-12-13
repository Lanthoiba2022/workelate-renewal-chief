import type { NextStep } from "@/lib/types";

import { Badge, PersonName, RecordId } from "../ui";

const REMINDER_TONES: Record<string, "good" | "warn" | "info" | "neutral" | "bad"> = {
  keep: "info",
  create: "info",
  replace: "warn",
  cancel: "good",
  none: "neutral",
};

/** Who needs to do what now, and what happens to the one reminder. */
export function NextStepPanel({ next }: { next: NextStep }) {
  const { reminder } = next;
  return (
    <section aria-labelledby="next-heading" className="panel overflow-hidden">
      <div className="grid gap-0 lg:grid-cols-[1.3fr_1fr]">
        <div className="space-y-3 p-5">
          <p className="eyebrow">Who needs to do what now</p>
          <h2 id="next-heading" className="text-xl font-bold text-ink">
            {next.action_label}
          </h2>
          <p className="text-sm leading-relaxed text-ink-soft">{next.meaning}</p>
          <p className="text-sm text-ink-soft">
            <span className="font-medium text-ink">Why: </span>
            {next.why}
          </p>
          <dl className="flex flex-wrap gap-x-8 gap-y-2 pt-1">
            <div>
              <dt className="kv-label">Responsible now</dt>
              <dd className="mt-0.5 text-sm">
                <span className="text-base font-semibold text-ink">{next.responsible.name || "Not known"}</span>{" "}
                <Badge tone="brand">{next.responsible.role}</Badge>
              </dd>
            </div>
            <div>
              <dt className="kv-label">Owns the promise</dt>
              <dd className="mt-0.5 text-sm">
                <PersonName person={next.owner} showId={false} />
              </dd>
            </div>
            {next.reservation_open ? (
              <div>
                <dt className="kv-label">Reservation</dt>
                <dd className="mt-0.5 text-sm font-medium text-amber-900">Still open: no valid request yet</dd>
              </div>
            ) : null}
          </dl>
        </div>

        <div className="space-y-3 border-t border-line bg-slate-50 p-5 lg:border-t-0 lg:border-l">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-ink">Reminder</h3>
            <div className="flex flex-wrap gap-1.5">
              <Badge tone={REMINDER_TONES[reminder.decision] ?? "neutral"}>{reminder.label}</Badge>
              {reminder.surface_now ? (
                <Badge tone="warn">
                  <span aria-hidden="true">●</span> Surfaced now
                </Badge>
              ) : null}
            </div>
          </div>
          <dl className="grid grid-cols-2 gap-3">
            <div>
              <dt className="kv-label">Rings at</dt>
              <dd className="text-sm font-semibold text-ink">
                {reminder.ring ? reminder.ring.text : "No ring time"}
              </dd>
            </div>
            <div>
              <dt className="kv-label">For</dt>
              <dd className="text-sm text-ink">
                <PersonName person={reminder.ledger_owner} showId={false} />
              </dd>
            </div>
            {reminder.ledger ? (
              <div className="col-span-2">
                <dt className="kv-label">Reminder on file</dt>
                <dd>
                  <RecordId id={reminder.ledger} />
                </dd>
              </div>
            ) : null}
          </dl>
          <p className="text-sm leading-relaxed text-ink-soft">{reminder.text}</p>
          <p className="text-xs text-ink-muted">Simulated: no reminder is scheduled or sent.</p>
        </div>
      </div>
    </section>
  );
}
