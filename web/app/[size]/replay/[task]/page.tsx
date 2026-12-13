import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { ProofsPanel } from "@/components/replay/ProofsPanel";
import { ReplayExplorer, type StopView } from "@/components/replay/ReplayExplorer";
import { CopyButton } from "@/components/CopyButton";
import { Dot } from "@/components/ui";
import { istClock } from "@/lib/format";
import { getQuestions, getReplay } from "@/lib/server/data";
import { isValidId, parseSize } from "@/lib/sizes";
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
      <header className="space-y-3">
        <Link href={`/${size}`} className="link text-sm">
          ← All questions
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight text-ink">
          {replay.selection.task_title || "Renewal task"}
        </h1>
        <p className="flex flex-wrap items-center gap-x-1 text-sm text-ink-muted">
          {first && last ? (
            <>
              Replayed from <span className="font-medium text-ink">{first}</span> to{" "}
              <span className="font-medium text-ink">{last}</span>
              {replay.selection.starts_on ? ` on ${replay.selection.starts_on}` : ""} ·{" "}
            </>
          ) : null}
          {replay.selection.replayed} of {replay.selection.requests} questions
          {replay.selection.capped ? " (capped)" : ""} · task{" "}
          <code className="font-mono text-xs">{replay.selection.task}</code>
          <CopyButton value={replay.selection.task} />
        </p>
        <p className="text-sm text-ink-muted">
          <span className={`font-medium ${replay.ok ? "text-emerald-800" : "text-red-800"}`}>
            <Dot tone={replay.ok ? "good" : "bad"} />{" "}
            {replay.ok ? "Every check below passes" : "A check below failed"}
          </span>{" "}
          · simulated, nothing is sent
        </p>
      </header>

      {stops.length ? (
        <ReplayExplorer size={size} stops={stops} initial={initial} />
      ) : (
        <p className="panel p-6 text-sm text-ink-muted">No questions were asked about this task.</p>
      )}

      <ProofsPanel replay={replay} names={namesFrom(replay)} />
    </div>
  );
}
