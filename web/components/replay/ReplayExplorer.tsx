"use client";

import Link from "next/link";
import { useRef, useState, type KeyboardEvent } from "react";

import { CHANGE_LABELS, TABLE_LABELS, label } from "@/lib/format";
import { CHANGE_KEYS, type DatasetSize, type NewRecord, type StillNeedsToAct } from "@/lib/types";

/** One stop of the clock walk, as the page hands it to the browser. */
export interface StopView {
  clock: string;
  question: string;
  questionText: string | null;
  viewerName: string | null;
  refused: boolean;
  changed: boolean;
  newRecords: NewRecord[];
  state: Record<string, string[]>;
  changes: Record<string, string[]>;
  still: StillNeedsToAct | null;
  reminder: {
    proposal: string;
    effect: string;
    visible: number;
    ownerName: string | null;
    ringClock: string | null;
    surfaceNow: boolean;
  } | null;
}

function StillCard({ still }: { still: StillNeedsToAct }) {
  const name = still.viewer_name || "The viewer";
  return (
    <div
      className={`rounded-xl border-2 p-4 ${
        still.answer ? "border-amber-400 bg-amber-50 text-amber-950" : "border-emerald-400 bg-emerald-50 text-emerald-950"
      }`}
    >
      <p className="text-xs font-semibold tracking-wider uppercase opacity-80">
        Does {name} still need to act?
      </p>
      <p className="mt-1 text-2xl font-black">{still.answer ? "Yes" : "No"}</p>
      <p className="mt-1 text-sm">{still.reason}</p>
    </div>
  );
}

function StopDetail({ size, stop }: { size: DatasetSize; stop: StopView }) {
  if (stop.refused) {
    return (
      <div className="space-y-3">
        <div className="rounded-xl bg-slate-800 p-5 text-white">
          <p className="text-xs font-semibold tracking-wider text-slate-300 uppercase">Access refused</p>
          <p className="mt-1 text-lg font-semibold">
            This viewer has no current access to the room. Nothing is shown and nothing changes.
          </p>
        </div>
        <Link
          href={`/${size}/q/${stop.question}`}
          className="inline-block rounded-md px-2 py-1 font-mono text-sm font-semibold text-brand hover:bg-brand-tint"
        >
          {stop.question} →
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-sm text-ink-muted">
            <span className="font-semibold text-ink">{stop.clock}</span>
            {stop.viewerName ? ` · ${stop.viewerName} asks` : ""}
          </p>
          {stop.questionText ? (
            <p className="mt-1 text-base font-medium text-ink">“{stop.questionText}”</p>
          ) : null}
        </div>
        <Link
          href={`/${size}/q/${stop.question}`}
          className="shrink-0 rounded-md bg-brand px-3 py-1.5 text-sm font-semibold text-white hover:bg-brand-strong"
        >
          Open the full answer <span className="font-mono text-xs opacity-90">{stop.question}</span>
        </Link>
      </div>

      <div className="grid gap-4 lg:grid-cols-[1fr_1.6fr]">
        <div className="space-y-4">
          {stop.still ? <StillCard still={stop.still} /> : null}

          <div className="rounded-xl p-4 ring-1 ring-line ring-inset">
            <h3 className="text-sm font-semibold text-ink">New records since the last stop</h3>
            {stop.newRecords.length === 0 ? (
              <p className="mt-1 text-sm text-ink-muted">None arrived.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {stop.newRecords.map((record) => (
                  <li key={`${record.table}-${record.id}`} className="text-sm">
                    <p className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-ink">{record.clock}</span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[0.6875rem] font-semibold text-ink-soft">
                        {label(TABLE_LABELS, record.table)}
                      </span>
                      <code className="record-id">{record.id}</code>
                      {record.verdict ? (
                        <span
                          className={`text-xs font-semibold ${
                            record.verdict === "used" ? "text-emerald-800" : "text-ink-muted"
                          }`}
                        >
                          {record.verdict === "used" ? "used" : "set aside"}
                        </span>
                      ) : null}
                    </p>
                    <p className="mt-0.5 text-ink-soft">{record.label}</p>
                    {record.note ? <p className="text-xs text-ink-muted">{record.note}</p> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>

          {stop.reminder ? (
            <div className="rounded-xl p-4 ring-1 ring-line ring-inset">
              <h3 className="text-sm font-semibold text-ink">Reminder book (simulated)</h3>
              <dl className="mt-2 grid grid-cols-2 gap-2 text-sm">
                <div>
                  <dt className="kv-label">Proposal</dt>
                  <dd className="text-ink">{stop.reminder.proposal}</dd>
                </div>
                <div>
                  <dt className="kv-label">Effect</dt>
                  <dd className="text-ink">{stop.reminder.effect}</dd>
                </div>
                <div>
                  <dt className="kv-label">Visible reminders</dt>
                  <dd className="font-semibold text-ink">{stop.reminder.visible}</dd>
                </div>
                <div>
                  <dt className="kv-label">For · rings</dt>
                  <dd className="text-ink">
                    {stop.reminder.ownerName ?? "Nobody"}
                    {stop.reminder.ringClock ? ` · ${stop.reminder.ringClock}` : ""}
                    {stop.reminder.surfaceNow ? " (surfaced now)" : ""}
                  </dd>
                </div>
              </dl>
            </div>
          ) : null}
        </div>

        <div>
          <h3 className="mb-2 text-sm font-semibold text-ink">
            {stop.changed ? "What changed at this stop" : "Nothing changed at this stop"}
          </h3>
          <ul className="divide-y divide-line rounded-xl ring-1 ring-line">
            {CHANGE_KEYS.map((key) => {
              const changes = stop.changes[key] ?? [];
              const state = stop.state[key] ?? [];
              const changed = changes.length > 0;
              return (
                <li key={key} className={`grid grid-cols-[7.5rem_1fr] gap-3 px-4 py-3 ${changed ? "bg-sky-50" : ""}`}>
                  <span className="pt-0.5 text-xs font-semibold text-ink-muted uppercase">
                    {label(CHANGE_LABELS, key)}
                    {changed ? (
                      <span className="mt-1 block w-fit rounded-full bg-sky-700 px-1.5 py-0.5 text-[0.625rem] font-bold text-white normal-case">
                        changed
                      </span>
                    ) : null}
                  </span>
                  <div className="space-y-1 text-sm">
                    {changed
                      ? changes.map((line, index) => (
                          <p key={index} className="font-medium text-sky-950">
                            {line}
                          </p>
                        ))
                      : null}
                    {state.map((line, index) => (
                      <p key={`s-${index}`} className={changed ? "text-xs text-ink-muted" : "text-ink-soft"}>
                        {changed ? "Now: " : ""}
                        {line}
                      </p>
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </div>
  );
}

/** The timeline of stops; arrow keys move between them. */
export function ReplayExplorer({
  size,
  stops,
  initial,
}: {
  size: DatasetSize;
  stops: StopView[];
  initial: number;
}) {
  const [selected, setSelected] = useState(Math.min(Math.max(0, initial), stops.length - 1));
  const tabs = useRef<Array<HTMLButtonElement | null>>([]);

  function focusStop(index: number) {
    const next = (index + stops.length) % stops.length;
    setSelected(next);
    tabs.current[next]?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key === "ArrowRight") {
      event.preventDefault();
      focusStop(index + 1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      focusStop(index - 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      focusStop(0);
    } else if (event.key === "End") {
      event.preventDefault();
      focusStop(stops.length - 1);
    }
  }

  const current = stops[selected];
  if (!current) return null;

  return (
    <section aria-labelledby="timeline-heading" className="panel overflow-hidden">
      <div className="border-b border-line px-5 pt-4 pb-5">
        <h2 id="timeline-heading" className="text-lg font-semibold text-ink">
          The clock, stop by stop
        </h2>
        <p className="text-sm text-ink-muted">
          Select a stop to see what changed. Use the arrow keys to move along the timeline.
        </p>
        <div className="relative mt-5 overflow-x-auto pb-1">
          <div aria-hidden="true" className="absolute top-[1.375rem] right-6 left-6 h-0.5 bg-slate-300" />
          <div role="tablist" aria-label="Replay stops" className="relative flex min-w-max gap-2">
            {stops.map((stop, index) => {
              const active = index === selected;
              const dot = stop.refused
                ? "bg-slate-400"
                : stop.still?.answer === false
                  ? "bg-emerald-600"
                  : "bg-amber-500";
              return (
                <button
                  key={`${stop.question}-${index}`}
                  ref={(element) => {
                    tabs.current[index] = element;
                  }}
                  type="button"
                  role="tab"
                  id={`stop-tab-${index}`}
                  aria-selected={active}
                  aria-controls="stop-panel"
                  tabIndex={active ? 0 : -1}
                  onClick={() => setSelected(index)}
                  onKeyDown={(event) => onKeyDown(event, index)}
                  className={`flex w-32 flex-col items-center gap-1.5 rounded-lg px-2 py-1.5 text-center ${
                    active ? "bg-brand-tint ring-2 ring-brand" : "hover:bg-slate-50"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`grid h-5 w-5 place-items-center rounded-full ring-4 ring-white ${dot}`}
                  >
                    {stop.changed ? <span className="h-1.5 w-1.5 rounded-full bg-white" /> : null}
                  </span>
                  <span className="font-mono text-sm font-bold text-ink">{stop.clock}</span>
                  <span className="max-w-full truncate text-xs text-ink-soft">
                    {stop.refused ? "No access" : (stop.viewerName ?? "Viewer")}
                  </span>
                  <span className="text-[0.6875rem] font-medium text-ink-muted">
                    {stop.refused ? "refused" : stop.changed ? "changed" : "no change"}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        <ul className="mt-3 flex flex-wrap gap-4 text-xs text-ink-muted" aria-label="Legend">
          <li className="flex items-center gap-1.5">
            <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-amber-500" /> still needs to act
          </li>
          <li className="flex items-center gap-1.5">
            <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-emerald-600" /> nothing more needed for the buses
          </li>
          <li className="flex items-center gap-1.5">
            <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-slate-400" /> no access
          </li>
        </ul>
      </div>
      <div
        role="tabpanel"
        id="stop-panel"
        aria-labelledby={`stop-tab-${selected}`}
        tabIndex={0}
        className="p-5"
      >
        <StopDetail size={size} stop={current} />
      </div>
    </section>
  );
}
