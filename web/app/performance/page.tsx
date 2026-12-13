import type { Metadata } from "next";

import { Disclosure, PassBadge } from "@/components/ui";
import { microseconds, mib, seconds, thousands } from "@/lib/format";
import { getBench } from "@/lib/server/bench";
import type { BenchApproach, BenchDataset } from "@/lib/types";

export const metadata: Metadata = { title: "Performance" };

const METHOD_LABELS: Record<string, string> = {
  total_seconds: "Total seconds",
  peak_memory: "Peak memory",
  update_entry: "Time after one update (Entry)",
  update_staff: "Worst case: one staff record",
  update_baseline: "Time after one update (Baseline)",
  replay: "Replay",
  checker: "Checker points",
};

function updateTime(dataset: BenchDataset, approach: BenchApproach): number {
  return approach.update_method === "full_rerun"
    ? approach.update_seconds * 1_000_000
    : dataset.update.microseconds_median;
}

/** Headline figures for one dataset, then Baseline and Entry side by side. */
function DatasetCard({ dataset }: { dataset: BenchDataset }) {
  const baseline = dataset.approaches.find((a) => a.approach === "baseline");
  const entry = dataset.approaches.find((a) => a.approach === "entry");
  if (!baseline || !entry) return null;
  const rows = [
    {
      key: "total",
      label: "Total time",
      base: baseline.total.seconds_median,
      ours: entry.total.seconds_median,
      unit: seconds,
    },
    {
      key: "memory",
      label: "Peak memory",
      base: baseline.total.peak_mib,
      ours: entry.total.peak_mib,
      unit: mib,
    },
    {
      key: "update",
      label: "After one update",
      base: updateTime(dataset, baseline),
      ours: updateTime(dataset, entry),
      unit: microseconds,
    },
  ];
  return (
    <section aria-labelledby={`ds-${dataset.people}`} className="panel p-6">
      <h2 id={`ds-${dataset.people}`} className="text-base font-semibold text-ink">
        {thousands(dataset.people)} people
      </h2>
      <p className="text-xs text-ink-muted">
        {thousands(dataset.questions)} questions · {thousands(dataset.records)} records
      </p>

      <dl className="mt-4 grid grid-cols-2 gap-4 rounded-md bg-slate-50 p-4">
        <div>
          <dt className="text-xs text-ink-muted">Faster in total</dt>
          <dd className="text-2xl font-semibold text-ink tabular-nums">{thousands(dataset.speedup_total)}×</dd>
        </div>
        <div>
          <dt className="text-xs text-ink-muted">Faster after one update</dt>
          <dd className="text-2xl font-semibold text-ink tabular-nums">{thousands(dataset.speedup_update)}×</dd>
        </div>
      </dl>

      <table className="mt-4 w-full text-sm">
        <caption className="sr-only">Baseline and Entry at {thousands(dataset.people)} people</caption>
        <thead className="text-xs text-ink-muted">
          <tr>
            <th scope="col" className="py-2 text-left font-normal">
              <span className="sr-only">Measure</span>
            </th>
            <th scope="col" className="py-2 text-right font-normal">
              Baseline
            </th>
            <th scope="col" className="py-2 text-right font-normal">
              Entry
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row) => (
            <tr key={row.key}>
              <th scope="row" className="py-2.5 pr-4 text-left font-normal text-ink-soft">
                {row.label}
              </th>
              <td className="py-2.5 text-right text-ink-muted tabular-nums">{row.unit(row.base)}</td>
              <td className="py-2.5 text-right font-medium text-ink tabular-nums">{row.unit(row.ours)}</td>
            </tr>
          ))}
          <tr>
            <th scope="row" className="py-2.5 text-left font-normal text-ink-soft">
              Checker points
            </th>
            <td className="py-2.5 text-right text-ink-muted tabular-nums">
              {baseline.checker.points.toFixed(2)}/{baseline.checker.out_of}
            </td>
            <td className="py-2.5 text-right font-medium text-ink tabular-nums">
              {entry.checker.points.toFixed(2)}/{entry.checker.out_of}
            </td>
          </tr>
        </tbody>
      </table>
      <p className="mt-3 text-xs text-ink-muted">
        Answers byte-identical: {dataset.outputs.byte_identical ? "yes" : "no"}. One room record
        re-answers {dataset.update.questions_reanswered} of {thousands(dataset.update.questions_total)} questions;
        worst case (one staff record) {microseconds(dataset.update_staff.microseconds_median)}.
      </p>
    </section>
  );
}

export default function PerformancePage() {
  const bench = getBench();
  const env = bench.environment;

  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">Performance</h1>
        <p className="max-w-2xl text-[0.9375rem] leading-relaxed text-ink-soft">
          The indexed engine (Entry) against a simple version with no indexes (Baseline), on the
          same questions and machine. Both give identical answers; lower is better.
        </p>
        <p className="flex flex-wrap items-center gap-2 text-xs text-ink-muted">
          {env.machine} · {env.cpu_count} cores · {env.memory_gib} GiB · {env.python} · median of{" "}
          {bench.runs} runs
          <PassBadge passed={bench.guards_passed}>{bench.guards_passed ? "guards passed" : "guards failed"}</PassBadge>
        </p>
      </header>

      <div className="grid items-start gap-6 lg:grid-cols-2">
        {bench.datasets.map((dataset) => (
          <DatasetCard key={dataset.people} dataset={dataset} />
        ))}
      </div>

      <section aria-labelledby="method-heading" className="panel px-6 py-2">
        <h2 id="method-heading" className="sr-only">
          Method
        </h2>
        <Disclosure title="How it was measured" hint="A saved snapshot; this page runs nothing">
          <dl className="space-y-3">
            {Object.entries(bench.method).map(([key, text]) => (
              <div key={key} className="grid gap-1 md:grid-cols-[14rem_1fr] md:gap-4">
                <dt className="text-sm font-medium text-ink">{METHOD_LABELS[key] ?? key}</dt>
                <dd className="text-sm text-ink-soft">{text}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-4 text-xs text-ink-muted">
            Platform {env.platform}. Bare interpreter {seconds(bench.interpreter_floor.seconds_median)} ·{" "}
            {mib(bench.interpreter_floor.peak_mib)}. Reproduce from the repository root with{" "}
            <code className="font-mono">python3 chief.py bench data/1000/renewal data/10000/renewal --runs 5</code>.
          </p>
        </Disclosure>
      </section>
    </div>
  );
}
