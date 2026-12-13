import type { Metadata } from "next";

import { Bar } from "@/components/Bar";
import { Badge, PassBadge, SectionHeading } from "@/components/ui";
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

function updateCell(dataset: BenchDataset, approach: BenchApproach) {
  if (approach.update_method === "full_rerun") {
    return (
      <>
        <span className="font-mono tabular-nums">{microseconds(approach.update_seconds * 1_000_000)}</span>
        <span className="block text-xs text-ink-muted">full rerun</span>
      </>
    );
  }
  return (
    <>
      <span className="font-mono tabular-nums">{microseconds(dataset.update.microseconds_median)}</span>
      <span className="block text-xs text-ink-muted">
        worst case {microseconds(dataset.update_staff.microseconds_median)}
      </span>
    </>
  );
}

function BarGroup({
  title,
  unit,
  rows,
}: {
  title: string;
  unit: (value: number) => string;
  rows: Array<{ key: string; label: string; value: number; tone: string }>;
}) {
  const max = Math.max(...rows.map((row) => row.value), Number.MIN_VALUE);
  return (
    <figure className="space-y-2">
      <figcaption className="text-sm font-semibold text-ink">{title}</figcaption>
      <ul className="space-y-1.5">
        {rows.map((row) => (
          <li key={row.key} className="grid grid-cols-[9.5rem_1fr_5.5rem] items-center gap-3 text-sm">
            <span className="text-ink-soft">{row.label}</span>
            <Bar fraction={row.value / max} className={row.tone} height="h-4" minVisible={0.006} />
            <span className="text-right font-mono text-xs tabular-nums">{unit(row.value)}</span>
          </li>
        ))}
      </ul>
    </figure>
  );
}

export default function PerformancePage() {
  const bench = getBench();
  const env = bench.environment;
  const rows = bench.datasets.flatMap((dataset) =>
    dataset.approaches.map((approach) => ({ dataset, approach })),
  );

  return (
    <div className="space-y-6">
      <header className="panel p-5">
        <p className="eyebrow">Measured snapshot</p>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-ink">Performance</h1>
        <p className="mt-2 max-w-3xl text-sm text-ink-soft">
          The indexed engine (Entry) against a deliberately simple implementation with no indexes
          (Baseline), on the same questions and the same machine. Both give identical answers on
          every question. These figures were measured once by the command line and saved with the
          app; this page does not run the benchmark.
        </p>
        <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-sm">
          <div>
            <dt className="kv-label">Platform</dt>
            <dd className="font-mono text-[0.8125rem]">{env.platform}</dd>
          </div>
          <div>
            <dt className="kv-label">CPU cores · memory</dt>
            <dd>
              {env.cpu_count} cores · {env.memory_gib} GiB ({env.machine})
            </dd>
          </div>
          <div>
            <dt className="kv-label">Interpreter</dt>
            <dd>{env.python}</dd>
          </div>
          <div>
            <dt className="kv-label">Runs per figure</dt>
            <dd>{bench.runs}</dd>
          </div>
          <div>
            <dt className="kv-label">Bare interpreter</dt>
            <dd>
              {seconds(bench.interpreter_floor.seconds_median)} · {mib(bench.interpreter_floor.peak_mib)}
            </dd>
          </div>
          <div>
            <dt className="kv-label">Guards</dt>
            <dd>
              <PassBadge passed={bench.guards_passed}>{bench.guards_passed ? "passed" : "failed"}</PassBadge>
            </dd>
          </div>
        </dl>
      </header>

      <section aria-labelledby="results-heading" className="panel p-5">
        <SectionHeading id="results-heading" title="Results" eyebrow="Median of the runs; peak is the largest run" />
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Baseline and Entry at 1,000 and 10,000 people</caption>
            <thead className="border-b border-line text-xs text-ink-muted">
              <tr>
                <th scope="col" className="py-2 pr-3 text-right font-medium">People</th>
                <th scope="col" className="py-2 pr-3 font-medium">Approach</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">Total seconds</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">Peak memory</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">Time after one update</th>
                <th scope="col" className="py-2 text-right font-medium">Checker points</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map(({ dataset, approach }) => {
                const entry = approach.approach === "entry";
                return (
                  <tr key={`${dataset.people}-${approach.approach}`} className={entry ? "bg-brand-tint/50" : undefined}>
                    <td className="py-2.5 pr-3 text-right font-semibold tabular-nums">{thousands(dataset.people)}</td>
                    <th scope="row" className="py-2.5 pr-3 font-semibold text-ink">
                      {approach.label}
                    </th>
                    <td className="py-2.5 pr-3 text-right font-mono tabular-nums">
                      {seconds(approach.total.seconds_median)}
                    </td>
                    <td className="py-2.5 pr-3 text-right font-mono tabular-nums">{mib(approach.total.peak_mib)}</td>
                    <td className="py-2.5 pr-3 text-right">{updateCell(dataset, approach)}</td>
                    <td className="py-2.5 text-right">
                      <span className="font-mono tabular-nums">
                        {approach.checker.points.toFixed(2)}/{approach.checker.out_of}
                      </span>{" "}
                      <PassBadge passed={approach.checker.passed} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="bars-heading" className="panel p-5">
        <SectionHeading id="bars-heading" title="At a glance" eyebrow="Shorter is better" />
        <div className="grid gap-8 lg:grid-cols-2">
          {bench.datasets.map((dataset) => {
            const baseline = dataset.approaches.find((a) => a.approach === "baseline");
            const entry = dataset.approaches.find((a) => a.approach === "entry");
            if (!baseline || !entry) return null;
            return (
              <div key={dataset.people} className="space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-base font-semibold text-ink">
                    {thousands(dataset.people)} people · {thousands(dataset.questions)} questions ·{" "}
                    {thousands(dataset.records)} records
                  </h3>
                  <Badge tone="brand">{dataset.speedup_total}× faster in total</Badge>
                </div>
                <BarGroup
                  title="Total seconds"
                  unit={seconds}
                  rows={[
                    { key: "b", label: "Baseline", value: baseline.total.seconds_median, tone: "fill-slate-400" },
                    { key: "e", label: "Entry", value: entry.total.seconds_median, tone: "fill-sky-700" },
                  ]}
                />
                <BarGroup
                  title="Peak memory"
                  unit={mib}
                  rows={[
                    { key: "b", label: "Baseline", value: baseline.total.peak_mib, tone: "fill-slate-400" },
                    { key: "e", label: "Entry", value: entry.total.peak_mib, tone: "fill-sky-700" },
                  ]}
                />
                <BarGroup
                  title="Time after one update"
                  unit={(value) => microseconds(value)}
                  rows={[
                    {
                      key: "b",
                      label: "Baseline (full rerun)",
                      value: baseline.update_seconds * 1_000_000,
                      tone: "fill-slate-400",
                    },
                    {
                      key: "w",
                      label: "Entry, worst case",
                      value: dataset.update_staff.microseconds_median,
                      tone: "fill-sky-500",
                    },
                    {
                      key: "e",
                      label: "Entry, one record",
                      value: dataset.update.microseconds_median,
                      tone: "fill-sky-700",
                    },
                  ]}
                />
                <p className="text-xs text-ink-muted">
                  One {dataset.update.table ?? "room"} record re-reads {dataset.update.room_records ?? "–"} of{" "}
                  {thousands(dataset.update.dataset_records)} records and re-answers{" "}
                  {dataset.update.questions_reanswered} of {thousands(dataset.update.questions_total)} questions.
                  Across {dataset.update_sample.records} sampled single-record updates the median is{" "}
                  {microseconds(dataset.update_sample.microseconds_median)}. Outputs byte-identical:{" "}
                  {dataset.outputs.byte_identical ? "yes" : "no"}.
                </p>
              </div>
            );
          })}
        </div>
      </section>

      <section aria-labelledby="method-heading" className="panel p-5">
        <SectionHeading id="method-heading" title="How it was measured" />
        <dl className="space-y-3">
          {Object.entries(bench.method).map(([key, text]) => (
            <div key={key} className="grid gap-1 md:grid-cols-[16rem_1fr] md:gap-4">
              <dt className="text-sm font-semibold text-ink">{METHOD_LABELS[key] ?? key}</dt>
              <dd className="text-sm text-ink-soft">{text}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-4 text-xs text-ink-muted">
          Reproduce with{" "}
          <code className="font-mono">python3 chief.py bench data/1000/renewal data/10000/renewal --runs 5</code> from
          the repository root.
        </p>
      </section>
    </div>
  );
}
