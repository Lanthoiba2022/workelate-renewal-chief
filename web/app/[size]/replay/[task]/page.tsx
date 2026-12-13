import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { ProofsPanel } from "@/components/replay/ProofsPanel";
import { ReplayExplorer, type StopView } from "@/components/replay/ReplayExplorer";
import { Badge, RecordId } from "@/components/ui";
import { istClock } from "@/lib/format";
import { getQuestions, getReplay } from "@/lib/server/data";
import { SIZE_LABELS, isValidId, parseSize } from "@/lib/sizes";
import type { Replay } from "@/lib/types";

interface PageProps {
  params: Promise<{ size: string; task: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { size, task } = await params;
  return { title: parseSize(size) && isValidId(task) ? `Replay ${task}` : "Not found" };
}

/** Staff ids to names, as the replay itself reports them. */
function namesFrom(replay: Replay): Map<string, string> {
  const names = new Map<string, string>();
  for (const stop of replay.stops) {
    if (stop.viewer && stop.viewer_name) names.set(stop.viewer, stop.viewer_name);
    if (stop.reminder?.owner && stop.reminder.owner_name) {
      names.set(stop.reminder.owner, stop.reminder.owner_name);
    }
  }
  return names;
}

export default async function ReplayPage({ params, searchParams }: PageProps) {
  const { size: rawSize, task } = await params;
  const size = parseSize(rawSize);
  if (!size || !isValidId(task)) notFound();

  const [replay, questions] = await Promise.all([getReplay(size, task), getQuestions(size)]);
  if (!replay) notFound();

  const stops: StopView[] = replay.stops.map((stop) => ({
    clock: stop.clock,
    question: stop.question,
    questionText: stop.refused ? null : (questions.byId.get(stop.question)?.text ?? null),
    viewerName: stop.viewer_name,
    refused: stop.refused,
    changed: stop.changed,
    newRecords: stop.new_records,
    state: Object.fromEntries(Object.entries(stop.state).map(([key, lines]) => [key, lines ?? []])),
    changes: Object.fromEntries(Object.entries(stop.changes).map(([key, lines]) => [key, lines ?? []])),
    still: stop.still_needs_to_act,
    reminder: stop.reminder
      ? {
          proposal: stop.reminder.proposal_label ?? stop.reminder.proposal,
          effect: stop.reminder.effect,
          visible: stop.reminder.visible,
          ownerName: stop.reminder.owner_name,
          ringClock: stop.reminder.ring ? istClock(stop.reminder.ring) : null,
          surfaceNow: stop.reminder.surface_now,
        }
      : null,
  }));

  const requested = Number.parseInt(String((await searchParams).stop ?? ""), 10);
  const firstGranted = Math.max(0, stops.findIndex((stop) => !stop.refused));
  const initial = Number.isFinite(requested) && requested >= 0 && requested < stops.length ? requested : firstGranted;

  const first = replay.stops[0]?.clock;
  const last = replay.stops[replay.stops.length - 1]?.clock;

  return (
    <div className="space-y-6">
      <header className="panel flex flex-wrap items-start justify-between gap-4 p-5">
        <div>
          <nav aria-label="Breadcrumb" className="text-xs text-ink-muted">
            <Link href={`/${size}`} className="font-medium text-brand hover:underline">
              Overview
            </Link>{" "}
            / Replay
          </nav>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-ink">
            {replay.selection.task_title || "Renewal task"}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-ink-soft">
            <span>
              Task <RecordId id={replay.selection.task} />
            </span>
            <span>{SIZE_LABELS[size].long}</span>
            {first && last ? (
              <span>
                <span className="font-semibold text-ink">{first}</span> →{" "}
                <span className="font-semibold text-ink">{last}</span>
                {replay.selection.starts_on ? ` · ${replay.selection.starts_on}` : ""}
              </span>
            ) : null}
            <span>
              {replay.selection.replayed} of {replay.selection.requests} requests
              {replay.selection.capped ? " (capped)" : ""}
            </span>
          </div>
        </div>
        <div className="flex flex-col items-end gap-2">
          <Badge tone="neutral">Simulated: nothing is sent</Badge>
          <Badge tone={replay.ok ? "good" : "bad"}>{replay.ok ? "✓ Every proof passes" : "✗ A proof failed"}</Badge>
        </div>
      </header>

      {stops.length ? (
        <ReplayExplorer size={size} stops={stops} initial={initial} />
      ) : (
        <div className="panel p-6 text-sm text-ink-muted">No requests were made about this task.</div>
      )}

      <ProofsPanel replay={replay} names={namesFrom(replay)} />
    </div>
  );
}
