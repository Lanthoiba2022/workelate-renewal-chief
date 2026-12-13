import { PROMISE_STATE_LABELS, label, minutesText } from "@/lib/format";
import type { Buses, Verdict } from "@/lib/types";

import { promiseTone } from "../StatusChips";
import { Badge, Field, PersonName, RecordId } from "../ui";

/** The exact opening of a valid request, with its trailing space made visible. */
function HoldPrefix({ value }: { value: string }) {
  const trimmed = value.replace(/ +$/, "");
  const trailing = value.length - trimmed.length;
  return (
    <span className="inline-flex items-center gap-2">
      <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[0.8125rem] text-ink">
        {trimmed}
        {trailing > 0 ? (
          <span className="text-ink-muted" aria-hidden="true">
            {"␣".repeat(trailing)}
          </span>
        ) : null}
      </code>
      {trailing > 0 ? <span className="text-xs text-ink-muted">ends with a space</span> : null}
    </span>
  );
}

/** Buses: who owns the promise, where it stands, and what a valid request needs. */
export function BusesPanel({ buses, verdict }: { buses: Buses; verdict: Verdict }) {
  const reserved = verdict.status === "reserved";
  return (
    <section aria-labelledby="buses-heading" className="panel flex flex-col">
      <div className="border-b border-line px-5 py-4">
        <p className="eyebrow">Decision 1</p>
        <h2 id="buses-heading" className="text-lg font-semibold text-ink">
          Buses — what can be done
        </h2>
      </div>

      <div className="flex-1 space-y-5 px-5 py-4">
        {!buses.known ? (
          <p className="rounded-md bg-slate-100 p-3 text-sm text-ink-soft">
            The signed agreement cannot be used, so the booking desk, the lot and the cut-off are
            not known.
          </p>
        ) : null}

        <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
          <Field label="Owns the promise now">
            <PersonName person={buses.owner} />
          </Field>
          <Field label="Handoff">
            {buses.handoff ? (
              <span>
                Accepted {buses.handoff.accepted?.text ?? ""} · <RecordId id={buses.handoff.id} />
              </span>
            ) : (
              <span className="text-ink-muted">None accepted; the task owner still owns it</span>
            )}
          </Field>
          <Field label="Promised request due">
            <span className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{buses.promise.due?.text ?? "Not known"}</span>
              <Badge tone={promiseTone(buses.promise.state)}>
                {label(PROMISE_STATE_LABELS, buses.promise.state)}
              </Badge>
            </span>
          </Field>
          <Field label="Supplier cut-off">
            <span className="font-medium">{buses.cutoff?.text ?? "Not known"}</span>
            {buses.minutes_to_cutoff !== null ? (
              <span className="text-ink-muted">
                {" "}
                ·{" "}
                {buses.minutes_to_cutoff > 0
                  ? `${minutesText(buses.minutes_to_cutoff)} left`
                  : `passed ${minutesText(buses.minutes_to_cutoff)} ago`}
              </span>
            ) : null}
          </Field>
          <Field label="Booking desk">
            {buses.desk ? <code className="font-mono text-[0.8125rem] break-all">{buses.desk}</code> : "Not known"}
          </Field>
          <Field label="Lot">
            {buses.lot ? <code className="font-mono text-[0.8125rem]">{buses.lot}</code> : "Not known"}
          </Field>
        </dl>

        <p className="text-sm text-ink-soft">
          <span className="font-medium text-ink">Promise: </span>
          {buses.promise.reason}
        </p>

        {buses.receipt ? (
          <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3">
            <p className="text-sm font-semibold text-emerald-900">Reservation receipt</p>
            <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2">
              <Field label="Mail">
                <RecordId id={buses.receipt.id} />
              </Field>
              <Field label="Delivered">{buses.receipt.delivered?.text ?? "Not known"}</Field>
              <Field label="Sent by">
                <PersonName person={buses.receipt.sender} /> ({buses.receipt.sender_role})
              </Field>
              <Field label="Against the promise">
                <Badge tone={promiseTone(buses.receipt.timing)}>
                  {label(PROMISE_STATE_LABELS, buses.receipt.timing)}
                </Badge>
              </Field>
            </dl>
          </div>
        ) : null}

        {buses.valid_request.length > 0 ? (
          <div>
            <h3 className="text-sm font-semibold text-ink">
              {reserved ? "The receipt met every condition. A valid request:" : "To count, a request:"}
            </h3>
            <ul className="mt-2 space-y-1.5">
              {buses.valid_request.map((item) => (
                <li key={item} className="flex gap-2 text-sm text-ink-soft">
                  <span
                    aria-hidden="true"
                    className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-sm text-[0.625rem] font-bold text-white ${
                      reserved ? "bg-emerald-700" : "bg-slate-500"
                    }`}
                  >
                    {reserved ? "✓" : "•"}
                  </span>
                  <span>{item}</span>
                </li>
              ))}
            </ul>
            {buses.hold_prefix ? (
              <p className="mt-3 text-sm text-ink-soft">
                Exact opening: <HoldPrefix value={buses.hold_prefix} />
              </p>
            ) : null}
          </div>
        ) : null}

        <p className="text-sm text-ink-muted">
          {buses.attempts_set_aside === 0
            ? "No other message was taken for a reservation."
            : `${buses.attempts_set_aside} message${buses.attempts_set_aside === 1 ? "" : "s"} that looked like a reservation ${
                buses.attempts_set_aside === 1 ? "was" : "were"
              } set aside; see “Evidence set aside” below.`}
        </p>
      </div>
    </section>
  );
}
