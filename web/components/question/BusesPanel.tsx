import { PROMISE_STATE_LABELS, label, minutesText } from "@/lib/format";
import type { Buses, Verdict } from "@/lib/types";

import { promiseTone } from "../StatusChips";
import { Badge, PersonName, Row } from "../ui";

/** The exact opening of a valid request, with its trailing space made visible. */
function HoldPrefix({ value }: { value: string }) {
  const trimmed = value.replace(/ +$/, "");
  const trailing = value.length - trimmed.length;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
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
    <section aria-labelledby="buses-heading" className="panel p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id="buses-heading" className="text-base font-semibold text-ink">
          Buses
        </h2>
        <span className="text-xs text-ink-muted">Holding them commits to no price</span>
      </div>

      {!buses.known ? (
        <p className="mt-3 rounded-md bg-slate-50 p-3 text-sm text-ink-soft">
          The signed agreement cannot be used, so the booking desk, the lot and the cut-off are not
          known.
        </p>
      ) : null}

      <dl className="mt-3 divide-y divide-line">
        <Row label="Owner now">
          <PersonName person={buses.owner} showId={false} />
          {buses.handoff ? (
            <span className="block text-xs text-ink-muted">
              by handoff{buses.handoff.accepted ? `, accepted ${buses.handoff.accepted.text}` : ""}
            </span>
          ) : null}
        </Row>
        <Row label="Request due">
          <span className="inline-flex items-center gap-2">
            {buses.promise.due?.text ?? "Not known"}
            <Badge tone={promiseTone(buses.promise.state)}>
              {label(PROMISE_STATE_LABELS, buses.promise.state)}
            </Badge>
          </span>
          {buses.promise.reason ? (
            <span className="block text-xs text-ink-muted">{buses.promise.reason}</span>
          ) : null}
        </Row>
        <Row label="Supplier cut-off">
          {buses.cutoff?.text ?? "Not known"}
          {buses.minutes_to_cutoff !== null ? (
            <span className="text-ink-muted">
              {" · "}
              {buses.minutes_to_cutoff > 0
                ? `${minutesText(buses.minutes_to_cutoff)} left`
                : `passed ${minutesText(buses.minutes_to_cutoff)} ago`}
            </span>
          ) : null}
        </Row>
        <Row label="Booking desk">
          {buses.desk ? <code className="font-mono text-[0.8125rem] break-all">{buses.desk}</code> : "Not known"}
        </Row>
        <Row label="Lot">{buses.lot ? <code className="font-mono text-[0.8125rem]">{buses.lot}</code> : "Not known"}</Row>
        {buses.receipt ? (
          <Row label="Receipt">
            {buses.receipt.delivered?.text ?? "Delivered"} from{" "}
            <PersonName person={buses.receipt.sender} showId={false} />
            <span className="block text-xs text-ink-muted">
              {buses.receipt.sender_role} · {label(PROMISE_STATE_LABELS, buses.receipt.timing).toLowerCase()} ·{" "}
              <code className="font-mono">{buses.receipt.id}</code>
            </span>
          </Row>
        ) : null}
      </dl>

      {buses.valid_request.length > 0 ? (
        <details className="mt-3 border-t border-line pt-3">
          <summary className="flex items-center gap-2 text-sm font-medium text-ink">
            <span aria-hidden="true" className="chevron">
              ›
            </span>
            {reserved ? "Why the receipt counts" : "What makes a request count"}
          </summary>
          <ul className="mt-2 space-y-1 pl-5 text-sm text-ink-soft">
            {buses.valid_request.map((item) => (
              <li key={item} className="flex gap-2">
                <span aria-hidden="true" className={reserved ? "text-emerald-700" : "text-ink-muted"}>
                  {reserved ? "✓" : "–"}
                </span>
                <span>{item}</span>
              </li>
            ))}
          </ul>
          {buses.hold_prefix ? (
            <p className="mt-2 pl-5 text-sm text-ink-soft">
              Exact opening: <HoldPrefix value={buses.hold_prefix} />
            </p>
          ) : null}
        </details>
      ) : null}
    </section>
  );
}
