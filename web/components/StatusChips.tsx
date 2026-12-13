import { PROMISE_STATE_LABELS, label } from "@/lib/format";

import { Badge, type Tone } from "./ui";

const PROMISE_TONES: Record<string, Tone> = {
  open: "info",
  overdue: "warn",
  late: "good",
  kept: "good",
  expired: "bad",
};

/** The follow-up state the engine gave for one question. */
export function FollowupChip({
  state,
  refused,
}: {
  state: string | null;
  refused: boolean | null;
}) {
  if (refused) return <Badge tone="neutral">No access</Badge>;
  if (!state) return <span className="text-xs text-ink-muted">–</span>;
  return (
    <Badge tone={PROMISE_TONES[state] ?? "neutral"}>
      <span className="sr-only">Hold request: </span>
      {label(PROMISE_STATE_LABELS, state)}
    </Badge>
  );
}

export function promiseTone(state: string): Tone {
  return PROMISE_TONES[state] ?? "neutral";
}
