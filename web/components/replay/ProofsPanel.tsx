import type { ReactNode } from "react";

import { istClock } from "@/lib/format";
import type { LiveReport, Replay, TwiceReport } from "@/lib/types";

import { PassBadge } from "../ui";

function ProofCard({
  title,
  passed,
  summary,
  children,
}: {
  title: string;
  passed: boolean;
  summary: string;
  children?: ReactNode;
}) {
  return (
    <details className="border-t border-line first-of-type:border-t-0">
      <summary className="flex items-center justify-between gap-3 py-3.5">
        <span className="flex items-center gap-2 text-sm font-medium text-ink">
          <span aria-hidden="true" className="chevron">
            ›
          </span>
          {title}
        </span>
        <PassBadge passed={passed} />
      </summary>
      <div className="pb-5 pl-5">
        <p className="text-sm text-ink-soft">{summary}</p>
        {children ? <div className="mt-3">{children}</div> : null}
      </div>
    </details>
  );
}

function Twice({ twice, names }: { twice: TwiceReport; names: Map<string, string> }) {
  const who = (id: string | null | undefined) => (id ? (names.get(id) ?? id) : "nobody");
  return (
    <ProofCard
      title="Replay every request twice"
      passed={twice.passed}
      summary={`${twice.requests} requests answered twice: ${
        twice.all_identical ? "identical bytes every time" : "some answers differ"
      }; ${twice.at_most_one_reminder ? "never more than one visible reminder" : "more than one reminder became visible"}; ${
        twice.drafts_sent
      } drafts sent; ${twice.repeats_ignored} repeats ignored.`}
    >
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <caption className="sr-only">Each request and its repeat</caption>
          <thead className="text-ink-muted">
            <tr>
              <th scope="col" className="py-1 pr-2 font-medium">Time</th>
              <th scope="col" className="py-1 pr-2 font-medium">Question</th>
              <th scope="col" className="py-1 pr-2 font-medium">Bytes</th>
              <th scope="col" className="py-1 pr-2 font-medium">SHA-256 (prefix)</th>
              <th scope="col" className="py-1 pr-2 font-medium">Reminders</th>
              <th scope="col" className="py-1 font-medium">Repeat</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {twice.proofs.map((proof, index) => (
              <tr key={`${proof.question}-${index}`}>
                <td className="py-1 pr-2 font-mono whitespace-nowrap">{proof.clock}</td>
                <td className="py-1 pr-2 font-mono">{proof.question}</td>
                <td className="py-1 pr-2 tabular-nums">{proof.bytes}</td>
                <td className="py-1 pr-2 font-mono">{proof.sha256}</td>
                <td className="py-1 pr-2">{proof.refused ? "refused" : (proof.reminders_visible ?? "–")}</td>
                <td className="py-1">
                  <PassBadge passed={proof.identical}>{proof.identical ? "identical" : "differs"}</PassBadge>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {twice.reminder_log.length ? (
        <div className="mt-3">
          <h4 className="text-xs font-semibold text-ink">Reminder book, in order</h4>
          <ol className="mt-1 space-y-0.5 text-xs text-ink-soft">
            {twice.reminder_log.map((entry, index) => (
              <li key={index}>
                <span className="font-semibold text-ink">{entry.effect}</span> ({entry.proposal}):{" "}
                {entry.before ? `${who(entry.before.owner)} at ${istClock(entry.before.ring)}` : "none"} →{" "}
                {entry.after ? `${who(entry.after.owner)} at ${istClock(entry.after.ring)}` : "none"}
              </li>
            ))}
          </ol>
          <p className="mt-1 text-xs text-ink-muted">
            Visible at the end: {twice.reminders_visible_at_end}. Store unchanged:{" "}
            {twice.store_unchanged ? "yes" : "no"}.
          </p>
        </div>
      ) : null}
    </ProofCard>
  );
}

function Live({ live }: { live: LiveReport }) {
  if (!live.available) {
    return (
      <ProofCard
        title="Live feed"
        passed={live.passed}
        summary="No request in this replay has access, so no later record is described."
      />
    );
  }
  return (
    <>
      <ProofCard
        title="Live feed: every event delivered twice"
        passed={live.passed}
        summary={`${live.deliveries ?? 0} deliveries from ${live.starts_clock ?? "the first stop"}: ${
          live.duplicates_ignored ?? 0
        } repeats ignored, ${live.re_answered_total ?? 0} answers re-computed on first arrival and ${
          live.re_answered_on_replay_total ?? 0
        } on repeat. ${live.matches_full_load ? "The result matches a full reload" : "The result differs from a full reload"} across ${
          live.answers_compared ?? 0
        } answers.`}
      >
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <caption className="sr-only">Each later record, delivered twice</caption>
            <thead className="text-ink-muted">
              <tr>
                <th scope="col" className="py-1 pr-2 font-medium">#</th>
                <th scope="col" className="py-1 pr-2 font-medium">Time</th>
                <th scope="col" className="py-1 pr-2 font-medium">Record</th>
                <th scope="col" className="py-1 pr-2 font-medium">First delivery</th>
                <th scope="col" className="py-1 pr-2 font-medium">Second delivery</th>
                <th scope="col" className="py-1 font-medium">Re-answered (first → repeat)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {live.events.map((event) => (
                <tr key={event.sequence} className="align-top">
                  <td className="py-1 pr-2 tabular-nums">{event.sequence}</td>
                  <td className="py-1 pr-2 font-mono whitespace-nowrap">{event.clock}</td>
                  <td className="py-1 pr-2">
                    <span className="block text-ink">{event.label}</span>
                    <code className="record-id text-[0.6875rem]">{event.id}</code>
                  </td>
                  <td className="py-1 pr-2">
                    <span className="font-medium text-ink">{event.first}</span>
                  </td>
                  <td className="py-1 pr-2">
                    <span className="text-ink-soft">{event.replay}</span>
                  </td>
                  <td className="py-1 tabular-nums">
                    {event.re_answered} → {event.re_answered_on_replay}
                    <span className="block text-ink-muted">{event.answers_changed} changed</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-2 text-xs text-ink-muted">{live.events_scope}</p>
      </ProofCard>

      <ProofCard
        title="Out-of-order delivery"
        passed={live.out_of_order.length > 0 && live.out_of_order.every((item) => item.matches_full_load)}
        summary={
          live.out_of_order.every((item) => item.matches_full_load)
            ? "The same records delivered in a different order give the same answers as a full reload."
            : "A different delivery order gave different answers from a full reload."
        }
      >
        <ul className="space-y-1 text-xs">
          {live.out_of_order.map((item) => (
            <li key={item.order} className="flex flex-wrap items-center gap-2">
              <PassBadge passed={item.matches_full_load}>{item.matches_full_load ? "matches" : "differs"}</PassBadge>
              <span className="text-ink-soft">{item.order}</span>
              <code className="record-id text-[0.6875rem]">{item.sha256}</code>
            </li>
          ))}
        </ul>
      </ProofCard>

      {live.correction ? (
        <ProofCard
          title="A later correction"
          passed={live.correction.passed}
          summary={`${live.correction.label} (${live.correction.clock}) is corrected at ${istClock(
            live.correction.corrected_at,
          )}: ${live.correction.field} “${live.correction.was}” becomes “${live.correction.now}”. ${
            live.correction.answers_differing_from_uncorrected
          } answers change, the repeat is a ${live.correction.replay}, and the result ${
            live.correction.matches_full_load ? "matches" : "does not match"
          } a full reload.`}
        >
          <p className="text-xs text-ink-muted">
            Record <code className="record-id text-[0.6875rem]">{live.correction.id}</code> · reload digest{" "}
            <code className="record-id text-[0.6875rem]">{live.correction.full_load_sha256}</code>
          </p>
        </ProofCard>
      ) : null}
    </>
  );
}

/** Replays, duplicates, reordering and corrections, each with its pass mark. */
export function ProofsPanel({ replay, names }: { replay: Replay; names: Map<string, string> }) {
  return (
    <section aria-labelledby="proofs-heading" className="panel px-6 pt-5 pb-2">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 id="proofs-heading" className="text-base font-semibold text-ink">
          Checks
        </h2>
        <p className="text-xs text-ink-muted">Repeats, live updates, reordering and corrections</p>
      </div>
      <div className="mt-2">
        {replay.twice ? <Twice twice={replay.twice} names={names} /> : null}
        {replay.live ? <Live live={replay.live} /> : null}
        <ProofCard
          title="Input files unchanged"
          passed={replay.input.unchanged}
          summary={
            replay.input.unchanged
              ? `${replay.input.files} input files hash to the same digest before and after the replay.`
              : `The input files changed during the replay.`
          }
        >
          <code className="block font-mono text-[0.6875rem] break-all text-ink-muted">{replay.input.sha256}</code>
        </ProofCard>
      </div>
      <p className="border-t border-line py-3 text-xs text-ink-muted">{replay.notice}</p>
    </section>
  );
}
