import { inr } from "@/lib/format";
import type { Charges, Offer, Policy, Price, Unavailable, Vote } from "@/lib/types";

import { Bar } from "../Bar";
import { Badge, PersonName, RecordId } from "../ui";

function isAvailable<T extends { available: true }>(value: T | Unavailable): value is T {
  return value.available === true;
}

function NotAvailable({ what, reason }: { what: string; reason: string }) {
  return (
    <p className="rounded-md bg-slate-100 p-3 text-sm text-ink-soft">
      <span className="font-medium text-ink">{what} not known.</span> {reason}
    </p>
  );
}

/** Signed price, today's price and the offer, side by side as bars. */
function Progression({ charges, offer }: { charges: Charges; offer: Offer | null }) {
  const rows = [
    {
      key: "original",
      label: "Signed",
      note: "original agreement",
      value: charges.original_annual,
      bar: "fill-slate-400",
    },
    {
      key: "today",
      label: "Today",
      note: charges.riders.length
        ? `with rider${charges.riders.length === 1 ? "" : "s"} ${charges.riders.map((r) => r.series).join(", ")}`
        : "no rider in effect",
      value: charges.current_annual,
      bar: "fill-sky-700",
    },
    ...(offer
      ? [
          {
            key: "offer",
            label: "Offer",
            note: `revision ${offer.revision}, yearly`,
            value: offer.annual,
            bar: "fill-amber-600",
          },
        ]
      : []),
  ];
  const max = Math.max(...rows.map((row) => row.value), 1);
  return (
    <div>
      <h3 className="sr-only">Price progression, a year</h3>
      <ol className="space-y-2.5">
        {rows.map((row, index) => (
          <li key={row.key} className="grid grid-cols-[4.5rem_1fr_7.5rem] items-center gap-3">
            <span className="text-sm font-semibold text-ink">
              {index > 0 ? (
                <span aria-hidden="true" className="mr-1 text-ink-muted">
                  →
                </span>
              ) : null}
              {row.label}
            </span>
            <span>
              <Bar fraction={row.value / max} className={row.bar} />
              <span className="mt-0.5 block text-[0.6875rem] text-ink-muted">{row.note}</span>
            </span>
            <span className="text-right font-mono text-sm font-semibold text-ink tabular-nums">
              {inr(row.value)}
            </span>
          </li>
        ))}
      </ol>
      {charges.riders.length ? (
        <ul className="mt-2 space-y-0.5 text-xs text-ink-muted">
          {charges.riders.map((rider) => (
            <li key={rider.id}>
              Rider series {rider.series}: {rider.change_annual >= 0 ? "+" : ""}
              {inr(rider.change_annual)} a year · <code className="record-id">{rider.id}</code>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function Increase({ offer }: { offer: Offer }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="rounded-lg bg-amber-50 p-3 ring-1 ring-amber-300 ring-inset">
        <p className="text-xs font-semibold text-amber-900">Real yearly increase on today’s price</p>
        <p className="mt-1 text-2xl font-bold text-amber-950 tabular-nums">
          {offer.increase.percent}
          <span className="ml-2 font-mono text-base font-semibold">+{inr(offer.increase.amount)}</span>
        </p>
      </div>
      {offer.increase_over_original ? (
        <div className="rounded-lg bg-slate-50 p-3 ring-1 ring-line ring-inset">
          <p className="text-xs font-semibold text-ink-muted">Over the originally signed price</p>
          <p className="mt-1 text-2xl font-bold text-ink tabular-nums">
            {offer.increase_over_original.percent}
            <span className="ml-2 font-mono text-base font-semibold">
              +{inr(offer.increase_over_original.amount)}
            </span>
          </p>
        </div>
      ) : null}
    </div>
  );
}

function HeadlineCaveat({ offer }: { offer: Offer }) {
  const headline = offer.headline;
  if (!headline) return null;
  return (
    <div className="rounded-lg border-l-4 border-amber-500 bg-amber-50 p-3 text-sm text-amber-950" role="note">
      <p className="font-semibold">
        {headline.stated_in_letter
          ? `The supplier’s letter says ${headline.fleet_only.percent}; the real increase is ${headline.real.percent}.`
          : `A fleet-only figure would read ${headline.fleet_only.percent}; the real increase is ${headline.real.percent}.`}
      </p>
      <p className="mt-1">
        {headline.fleet_only.percent} ({inr(headline.fleet_only.amount)}) counts the fleet line only and
        leaves out the mandatory dispatch charge of {inr(headline.left_out_annual)} a year.
      </p>
    </div>
  );
}

function CostSplit({ offer }: { offer: Offer }) {
  return (
    <table className="w-full text-sm">
      <caption className="mb-1 text-left text-sm font-semibold text-ink">
        Offer revision {offer.revision}: recurring and one-time
      </caption>
      <tbody className="divide-y divide-line">
        <tr>
          <th scope="row" className="py-1.5 text-left font-normal text-ink-soft">
            Fleet, a year
          </th>
          <td className="py-1.5 text-right font-mono tabular-nums">{inr(offer.fleet_annual)}</td>
        </tr>
        <tr>
          <th scope="row" className="py-1.5 text-left font-normal text-ink-soft">
            Mandatory dispatch, a year
          </th>
          <td className="py-1.5 text-right font-mono tabular-nums">{inr(offer.dispatch_annual)}</td>
        </tr>
        <tr className="font-semibold">
          <th scope="row" className="py-1.5 text-left">
            Recurring, a year
          </th>
          <td className="py-1.5 text-right font-mono tabular-nums">{inr(offer.annual)}</td>
        </tr>
        <tr>
          <th scope="row" className="py-1.5 text-left font-normal text-ink-soft">
            One-time mobilisation <Badge tone="neutral">once</Badge>
          </th>
          <td className="py-1.5 text-right font-mono tabular-nums">{inr(offer.mobilisation_once)}</td>
        </tr>
        <tr className="font-semibold">
          <th scope="row" className="py-1.5 text-left">
            Year one in total
          </th>
          <td className="py-1.5 text-right font-mono tabular-nums">{inr(offer.year_one_total)}</td>
        </tr>
      </tbody>
    </table>
  );
}

function LimitRow({
  name,
  actual,
  limit,
  over,
  detail,
}: {
  name: string;
  actual: string;
  limit: string;
  over: boolean;
  detail?: string;
}) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-2">
      <div>
        <p className="text-sm font-medium text-ink">{name}</p>
        <p className="text-xs text-ink-muted">
          Offer <span className="font-mono font-semibold text-ink">{actual}</span> · limit{" "}
          <span className="font-mono font-semibold text-ink">{limit}</span>
          {detail ? ` · ${detail}` : ""}
        </p>
      </div>
      <Badge tone={over ? "bad" : "good"}>
        <span aria-hidden="true">{over ? "▲" : "✓"}</span>
        {over ? "Over limit" : "Within limit"}
      </Badge>
    </li>
  );
}

function Limits({ policy, offer }: { policy: Policy; offer: Offer | null }) {
  const excess = policy.year_one_excess;
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">Policy limits</h3>
        <span className="text-xs text-ink-muted">
          Policy <code className="record-id">{policy.id}</code>
        </span>
      </div>
      <ul className="divide-y divide-line">
        <LimitRow
          name="Increase rate"
          actual={offer ? offer.increase.percent : "not known"}
          limit={policy.max_percent}
          over={policy.rate_over}
        />
        <LimitRow
          name="Year one total"
          actual={offer ? inr(offer.year_one_total) : "not known"}
          limit={inr(policy.year_one_limit)}
          over={policy.year_one_over}
          detail={
            excess === null
              ? undefined
              : excess > 0
                ? `${inr(excess)} over`
                : `${inr(-excess)} headroom`
          }
        />
      </ul>
    </div>
  );
}

function VoteRow({ role, vote }: { role: string; vote: Vote }) {
  return (
    <tr className="align-top">
      <th scope="row" className="py-2 pr-2 text-left font-medium text-ink">
        {role}
        <span className="block text-xs font-normal text-ink-soft">
          <PersonName person={vote.officer} showId={false} />
        </span>
      </th>
      <td className="px-2 py-2">
        {vote.decision ? (
          <Badge tone={vote.counts ? "good" : "warn"}>“{vote.decision}”</Badge>
        ) : (
          <span className="text-xs text-ink-muted">No sign-off yet</span>
        )}
        {vote.signed ? <span className="block text-xs text-ink-muted">{vote.signed.text}</span> : null}
      </td>
      <td className="px-2 py-2 text-xs text-ink-muted">needs “{vote.must_say.join("” or “")}”</td>
      <td className="py-2 pl-2 text-right">
        <Badge tone={vote.counts ? "good" : "bad"}>{vote.counts ? "Counts" : "Does not count"}</Badge>
        {vote.sign_off ? (
          <span className="mt-0.5 block">
            <code className="record-id">{vote.sign_off}</code>
          </span>
        ) : null}
      </td>
    </tr>
  );
}

/** Price: what is paid, what is offered and how far the offer is approved. */
export function PricePanel({ price }: { price: Price }) {
  const charges = isAvailable(price.charges) ? price.charges : null;
  const offer = isAvailable(price.offer) ? price.offer : null;
  const policy = isAvailable(price.policy) ? price.policy : null;
  const signOffs = price.sign_offs;

  return (
    <section aria-labelledby="price-heading" className="panel flex flex-col">
      <div className="border-b border-line px-5 py-4">
        <p className="eyebrow">Decision 2</p>
        <h2 id="price-heading" className="text-lg font-semibold text-ink">
          Price — what can be agreed
        </h2>
      </div>

      <div className="flex-1 space-y-5 px-5 py-4">
        {charges ? (
          <Progression charges={charges} offer={offer} />
        ) : (
          <NotAvailable what="The signed price" reason={(price.charges as Unavailable).reason} />
        )}

        {offer ? (
          <>
            <Increase offer={offer} />
            <HeadlineCaveat offer={offer} />
            <p className="text-xs text-ink-muted">
              Quote <code className="record-id">{offer.quote}</code> · letter{" "}
              <code className="record-id">{offer.letter}</code>
              {offer.received ? ` · received ${offer.received.text}` : ""}
            </p>
            <CostSplit offer={offer} />
          </>
        ) : (
          <NotAvailable what="The latest valid offer" reason={(price.offer as Unavailable).reason} />
        )}

        {policy ? (
          <Limits policy={policy} offer={offer} />
        ) : (
          <NotAvailable what="The policy" reason={(price.policy as Unavailable).reason} />
        )}

        {signOffs ? (
          <div>
            <h3 className="text-sm font-semibold text-ink">
              Sign-offs on this exact quote
              {signOffs.revision !== null ? ` (revision ${signOffs.revision})` : ""}
            </h3>
            <table className="mt-1 w-full text-sm">
              <caption className="sr-only">Each officer’s latest decision on the quote on the table</caption>
              <tbody className="divide-y divide-line">
                <VoteRow role="VP" vote={signOffs.vp} />
                <VoteRow role="Finance" vote={signOffs.finance} />
              </tbody>
            </table>
          </div>
        ) : null}

        <dl className="grid grid-cols-2 gap-3">
          <div className="rounded-lg p-3 ring-1 ring-line ring-inset">
            <dt className="kv-label">Price cleared</dt>
            <dd className="mt-1">
              <Badge tone={price.cleared ? "good" : "bad"}>{price.cleared ? "Yes" : "No"}</Badge>
            </dd>
          </div>
          <div className="rounded-lg p-3 ring-1 ring-line ring-inset">
            <dt className="kv-label">Supplier contact</dt>
            <dd className="mt-1">
              <Badge tone={price.contact.paused ? "warn" : "good"}>
                {price.contact.paused ? "Paused by the VP" : "Not paused"}
              </Badge>
            </dd>
          </div>
        </dl>

        {price.contact.text ? (
          <figure className="rounded-lg bg-slate-50 p-3 ring-1 ring-line ring-inset">
            <blockquote className="text-sm text-ink">“{price.contact.text}”</blockquote>
            <figcaption className="mt-1 text-xs text-ink-muted">
              VP’s latest instruction on this task ·{" "}
              <PersonName person={price.contact.writer} showId={false} />
              {price.contact.written ? `, ${price.contact.written.text}` : ""}
              {price.contact.instruction ? (
                <>
                  {" "}
                  · <RecordId id={price.contact.instruction} copy={false} />
                </>
              ) : null}
            </figcaption>
          </figure>
        ) : (
          <p className="text-xs text-ink-muted">No instruction from the VP on this task.</p>
        )}

        <p
          className={`rounded-lg p-3 text-sm font-semibold ${
            price.authorises_agreement ? "bg-emerald-50 text-emerald-900" : "bg-slate-800 text-white"
          }`}
        >
          {price.caution}
        </p>
      </div>
    </section>
  );
}
