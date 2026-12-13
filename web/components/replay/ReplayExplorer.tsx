"use client";

import Link from "next/link";
import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { CHANGE_LABELS, TABLE_LABELS, label, sentence } from "@/lib/format";
import { CHANGE_KEYS, type DatasetSize, type NewRecord, type StillNeedsToAct } from "@/lib/types";

import { Dot } from "../ui";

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

function FoldedSection({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <details className="border-t border-line">
      <summary className="flex items-center justify-between gap-3 py-3">
        <span className="flex items-center gap-2 text-sm font-medium text-ink">
          <span aria-hidden="true" className="chevron">
            ›
          </span>
          {title}
        </span>
        {hint ? <span className="text-xs text-ink-muted">{hint}</span> : null}
      </summary>
      <div className="pb-4 pl-5">{children}</div>
    </details>
  );
}

function StopDetail({ size, stop }: { size: DatasetSize; stop: StopView }) {
  if (stop.refused) {
    return (
      <div className="space-y-3">
        <p className="text-sm text-ink-muted">
          <span className="font-medium text-ink">{stop.clock}</span> · a viewer without access asks
        </p>
        <p className="text-base font-medium text-ink">
          Access refused. Nothing is shown and nothing changes.
        </p>
        <Link href={`/${size}/q/${stop.question}`} className="link text-sm">
          See the refusal →
        </Link>
      </div>
    );
  }

  const changedKeys = CHANGE_KEYS.filter((key) => (stop.changes[key] ?? []).length > 0);
  const still = stop.still;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-sm text-ink-muted">
            <span className="font-medium text-ink">{stop.clock}</span>
            {stop.viewerName ? ` · ${stop.viewerName} asks` : ""}
          </p>
          {stop.questionText ? <p className="mt-1 text-base text-ink">“{stop.questionText}”</p> : null}
        </div>
        <Link href={`/${size}/q/${stop.question}`} className="btn-quiet shrink-0">
          Open the full answer →
        </Link>
      </div>

      {still ? (
        <div className="rounded-md bg-slate-50 p-4">
          <p className="flex items-center gap-2 text-sm text-ink">
            <Dot tone={still.answer ? "warn" : "good"} />
            Does {still.viewer_name || "the viewer"} still need to act?
            <span className="font-semibold">{still.answer ? "Yes" : "No"}</span>
          </p>
          <p className="mt-1 pl-4 text-sm text-ink-soft">{sentence(still.reason)}</p>
        </div>
      ) : null}

      <div>
        <h3 className="text-sm font-semibold text-ink">What changed since the last stop</h3>
        {changedKeys.length === 0 ? (
          <p className="mt-2 text-sm text-ink-muted">Nothing changed.</p>
        ) : (
          <dl className="mt-2 divide-y divide-line">
            {changedKeys.map((key) => (
              <div key={key} className="grid gap-1 py-2.5 sm:grid-cols-[8rem_1fr] sm:gap-4">
                <dt className="text-sm text-ink-muted">{label(CHANGE_LABELS, key)}</dt>
                <dd className="space-y-1 text-sm text-ink">
                  {(stop.changes[key] ?? []).map((line, index) => (
                    <p key={index}>{line}</p>
                  ))}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </div>

      <div>
        <FoldedSection title="Where everything stands">
          <dl className="divide-y divide-line">
            {CHANGE_KEYS.map((key) => (
              <div key={key} className="grid gap-1 py-2 sm:grid-cols-[8rem_1fr] sm:gap-4">
                <dt className="text-sm text-ink-muted">{label(CHANGE_LABELS, key)}</dt>
                <dd className="space-y-1 text-sm text-ink-soft">
                  {(stop.state[key] ?? []).map((line, index) => (
                    <p key={index}>{line}</p>
                  ))}
                </dd>
              </div>
            ))}
          </dl>
        </FoldedSection>
        <FoldedSection
          title="New records"
          hint={stop.newRecords.length === 0 ? "none" : String(stop.newRecords.length)}
        >
          {stop.newRecords.length === 0 ? (
            <p className="text-sm text-ink-muted">None arrived since the last stop.</p>
          ) : (
            <ul className="divide-y divide-line">
              {stop.newRecords.map((record) => (
                <li key={`${record.table}-${record.id}`} className="py-2 text-sm">
                  <p className="text-ink">
                    {record.label}
                    {record.verdict ? (
                      <span className={record.verdict === "used" ? "text-emerald-800" : "text-ink-muted"}>
                        {" · "}
                        {record.verdict === "used" ? "used" : "set aside"}
                      </span>
                    ) : null}
                  </p>
                  <p className="text-xs text-ink-muted">
                    {record.clock} · {label(TABLE_LABELS, record.table)}{" "}
                    <code className="font-mono">{record.id}</code>
                    {record.note ? ` · ${record.note}` : ""}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </FoldedSection>
        {stop.reminder ? (
          <FoldedSection title="Reminder book" hint="simulated">
            <p className="text-sm text-ink-soft">
              Proposal: {stop.reminder.proposal} · effect: {stop.reminder.effect} ·{" "}
              {stop.reminder.visible} visible
              {stop.reminder.ownerName ? ` · for ${stop.reminder.ownerName}` : ""}
              {stop.reminder.ringClock ? `, rings ${stop.reminder.ringClock}` : ""}
              {stop.reminder.surfaceNow ? " (shown now)" : ""}
            </p>
          </FoldedSection>
        ) : null}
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
    <section aria-labelledby="timeline-heading" className="panel">
      <div className="border-b border-line px-6 pt-5">
        <div className="flex flex-wrap items-baseline justify-between gap-3">
          <h2 id="timeline-heading" className="text-base font-semibold text-ink">
            Each question, in time order
          </h2>
          <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
            <span className="flex items-center gap-1.5">
              <Dot tone="warn" /> still needs to act
            </span>
            <span className="flex items-center gap-1.5">
              <Dot tone="good" /> nothing more needed
            </span>
            <span className="flex items-center gap-1.5">
              <Dot /> no access
            </span>
          </p>
        </div>
        <div role="tablist" aria-label="Replay stops" className="mt-3 flex gap-1 overflow-x-auto">
          {stops.map((stop, index) => {
            const active = index === selected;
            const tone = stop.refused ? "neutral" : stop.still?.answer === false ? "good" : "warn";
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
                className={`flex shrink-0 flex-col items-start gap-0.5 border-b-2 px-3 pt-1 pb-2.5 text-left transition-colors duration-150 ${
                  active ? "border-ink" : "border-transparent hover:border-line"
                }`}
              >
                <span className="flex items-center gap-1.5 text-sm font-medium text-ink tabular-nums">
                  <Dot tone={tone} />
                  {stop.clock}
                </span>
                <span className="max-w-[8rem] truncate text-xs text-ink-muted">
                  {stop.refused ? "No access" : (stop.viewerName ?? "Viewer")}
                  {stop.changed && !stop.refused ? " · changed" : ""}
                </span>
              </button>
            );
          })}
        </div>
      </div>
      <div
        role="tabpanel"
        id="stop-panel"
        aria-labelledby={`stop-tab-${selected}`}
        tabIndex={0}
        className="p-6"
      >
        <StopDetail size={size} stop={current} />
      </div>
    </section>
  );
}
