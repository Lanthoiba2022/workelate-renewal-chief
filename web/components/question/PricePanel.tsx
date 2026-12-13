import type { ReactNode } from "react";

import { inr } from "@/lib/format";
import type { Charges, Offer, Policy, Price, Unavailable, Vote } from "@/lib/types";

import { Bar } from "../Bar";
import { Badge, PersonName, Row } from "../ui";

function isAvailable<T extends { available: true }>(value: T | Unavailable): value is T {
  return value.available === true;
}

function NotAvailable({ what, reason }: { what: string; reason: string }) {
  return (
    <p className="rounded-md bg-slate-50 p-3 text-sm text-ink-soft">
      <span className="font-medium text-ink">{what} not known.</span> {reason}
    </p>
  );
}

function Figure({ label, value, note }: { label: string; value: string; note?: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-ink-muted">{label}</dt>
      <dd className="mt-0.5 text-lg font-semibold text-ink tabular-nums">{value}</dd>
      {note ? <dd className="text-xs text-ink-muted">{note}</dd> : null}
    </div>
  );
}

/** Today's price, the offer and the real increase: the three numbers that matter. */
function Figures({ charges, offer }: { charges: Charges | null; offer: Offer | null }) {
  return (
    <dl className="mt-4 grid grid-cols-2 gap-4 rounded-md bg-slate-50 p-4 sm:grid-cols-3">
      <Figure label="Today, a year" value={charges ? inr(charges.current_annual) : "—"} />
      <Figure
        label="Offer, a year"
        value={offer ? inr(offer.annual) : "—"}
        note={offer ? `revision ${offer.revision}` : "no valid offer"}
      />
      <Figure
        label="Real increase"
        value={offer ? offer.increase.percent : "—"}
        note={offer ? `+${inr(offer.increase.amount)}` : undefined}
      />
    </dl>
  );
}

function HeadlineCaveat({ offer }: { offer: Offer }) {
  const headline = offer.headline;
  if (!headline) return null;
  return (
    <p className="mt-3 border-l-2 border-amber-500 pl-3 text-sm text-ink-soft" role="note">
      <span className="font-medium text-ink">
        {headline.stated_in_letter
          ? `The letter says ${headline.fleet_only.percent}; the real increase is ${headline.real.percent}.`
          : `A fleet-only figure would read ${headline.fleet_only.percent}; the real increase is ${headline.real.percent}.`}
      </span>{" "}
      {headline.fleet_only.percent} leaves out the mandatory dispatch charge of {inr(headline.left_out_annual)} a
      year.
    </p>
  );
}

function Limit({ actual, over }: { actual: string | null; over: boolean }) {
  return (
    <span className="inline-flex items-center gap-2">
      {actual ? <span className="tabular-nums">{actual}</span> : null}
      <Badge tone={over ? "bad" : "good"}>{over ? "Over limit" : "Within limit"}</Badge>
    </span>
  );
}

function VoteValue({ vote }: { vote: Vote }) {
  if (!vote.decision) {
    return (
      <span className="inline-flex items-center gap-2">
        <span className="text-ink-muted">No sign-off yet</span>
        <Badge tone="bad">Does not count</Badge>
      </span>
    );
  }
  return (
    <span>
      <span className="inline-flex flex-wrap items-center justify-end gap-x-2 gap-y-1">
        “{vote.decision}”
        <Badge tone={vote.counts ? "good" : "bad"}>{vote.counts ? "Counts" : "Does not count"}</Badge>
      </span>
      <span className="block text-xs text-ink-muted">
        {vote.signed ? vote.signed.text : ""}
        {!vote.counts && vote.must_say.length ? `${vote.signed ? " · " : ""}needs “${vote.must_say.join("” or “")}”` : ""}
      </span>
    </span>
  );
}

/** Signed price, today's price and the offer, side by side as bars. */
function Progression({ charges, offer }: { charges: Charges; offer: Offer | null }) {
  const rows = [
    { key: "original", label: "Signed", value: charges.original_annual, bar: "fill-slate-300" },
    { key: "today", label: "Today", value: charges.current_annual, bar: "fill-slate-500" },
    ...(offer ? [{ key: "offer", label: "Offer", value: offer.annual, bar: "fill-brand" }] : []),
  ];
  const max = Math.max(...rows.map((row) => row.value), 1);
  return (
    <ol className="space-y-2" aria-label="Price a year: signed, today and offered">
      {rows.map((row) => (
        <li key={row.key} className="grid grid-cols-[3.5rem_1fr_7.5rem] items-center gap-3 text-sm">
          <span className="text-ink-soft">{row.label}</span>
          <Bar fraction={row.value / max} className={row.bar} height="h-2" />
          <span className="text-right tabular-nums">{inr(row.value)}</span>
        </li>
      ))}
    </ol>
  );
}

function LineItems({
  charges,
  offer,
  policy,
}: {
  charges: Charges | null;
  offer: Offer | null;
  policy: Policy | null;
}) {
  return (
    <div className="space-y-4 text-sm">
      {charges ? <Progression charges={charges} offer={offer} /> : null}
      {charges?.riders.length ? (
        <ul className="space-y-0.5 text-xs text-ink-muted">
          {charges.riders.map((rider) => (
            <li key={rider.id}>
              Rider {rider.series}: {rider.change_annual >= 0 ? "+" : ""}
              {inr(rider.change_annual)} a year · <code className="font-mono">{rider.id}</code>
            </li>
          ))}
        </ul>
      ) : null}
      {offer ? (
        <dl className="divide-y divide-line">
          <Row label="Fleet, a year">{inr(offer.fleet_annual)}</Row>
          <Row label="Mandatory dispatch, a year">{inr(offer.dispatch_annual)}</Row>
          <Row label="One-time mobilisation">{inr(offer.mobilisation_once)}</Row>
          <Row label="Year one in total">
            <span className="font-semibold">{inr(offer.year_one_total)}</span>
          </Row>
          {offer.increase_over_original ? (
            <Row label="Increase over the signed price">
              {offer.increase_over_original.percent} (+{inr(offer.increase_over_original.amount)})
            </Row>
          ) : null}
        </dl>
      ) : null}
      <p className="text-xs text-ink-muted">
        {offer ? (
          <>
            Quote <code className="font-mono">{offer.quote}</code> · letter{" "}
            <code className="font-mono">{offer.letter}</code>
            {offer.received ? `, received ${offer.received.text}` : ""}
          </>
        ) : null}
        {offer && policy ? " · " : null}
        {policy ? (
          <>
            policy <code className="font-mono">{policy.id}</code>
          </>
        ) : null}
      </p>
    </div>
  );
}

/** Price: what is paid, what is offered and how far the offer is approved. */
export function PricePanel({ price }: { price: Price }) {
  const charges = isAvailable(price.charges) ? price.charges : null;
  const offer = isAvailable(price.offer) ? price.offer : null;
  const policy = isAvailable(price.policy) ? price.policy : null;
  const signOffs = price.sign_offs;
  const contact = price.contact;

  return (
    <section aria-labelledby="price-heading" className="panel p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id="price-heading" className="text-base font-semibold text-ink">
          Price
        </h2>
        <span className="text-xs text-ink-muted">A separate decision</span>
      </div>

      <Figures charges={charges} offer={offer} />
      {!charges ? (
        <div className="mt-3">
          <NotAvailable what="The signed price" reason={(price.charges as Unavailable).reason} />
        </div>
      ) : null}
      {!offer ? (
        <div className="mt-3">
          <NotAvailable what="The latest valid offer" reason={(price.offer as Unavailable).reason} />
        </div>
      ) : (
        <HeadlineCaveat offer={offer} />
      )}

      <dl className="mt-3 divide-y divide-line">
        {policy ? (
          <>
            <Row label={`Increase limit ${policy.max_percent}`}>
              <Limit actual={offer ? offer.increase.percent : null} over={policy.rate_over} />
            </Row>
            <Row label={`Year one limit ${inr(policy.year_one_limit)}`}>
              <Limit actual={offer ? inr(offer.year_one_total) : null} over={policy.year_one_over} />
            </Row>
          </>
        ) : null}
        {signOffs ? (
          <>
            <Row label="VP sign-off">
              <VoteValue vote={signOffs.vp} />
            </Row>
            <Row label="Finance sign-off">
              <VoteValue vote={signOffs.finance} />
            </Row>
          </>
        ) : null}
        <Row label="Price cleared">
          <Badge tone={price.cleared ? "good" : "bad"}>{price.cleared ? "Yes" : "No"}</Badge>
        </Row>
        <Row label="Supplier contact">
          <Badge tone={contact.paused ? "warn" : "neutral"}>{contact.paused ? "Paused by the VP" : "Not paused"}</Badge>
        </Row>
      </dl>
      {!policy ? (
        <div className="mt-3">
          <NotAvailable what="The policy" reason={(price.policy as Unavailable).reason} />
        </div>
      ) : null}

      {contact.text ? (
        <figure className="mt-3 border-l-2 border-line pl-3">
          <blockquote className="text-sm text-ink">“{contact.text}”</blockquote>
          <figcaption className="mt-0.5 text-xs text-ink-muted">
            <PersonName person={contact.writer} showId={false} />
            {contact.written ? `, ${contact.written.text}` : ""}
          </figcaption>
        </figure>
      ) : null}

      <p className="mt-4 text-sm font-medium text-ink">{price.caution}</p>

      {charges || offer ? (
        <details className="mt-3 border-t border-line pt-3">
          <summary className="flex items-center gap-2 text-sm font-medium text-ink">
            <span aria-hidden="true" className="chevron">
              ›
            </span>
            Line items and sources
          </summary>
          <div className="mt-3 pl-5">
            <LineItems charges={charges} offer={offer} policy={policy} />
          </div>
        </details>
      ) : null}
    </section>
  );
}
