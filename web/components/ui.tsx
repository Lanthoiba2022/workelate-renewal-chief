import type { ReactNode } from "react";

import { CopyButton } from "./CopyButton";

export type Tone = "neutral" | "good" | "bad" | "warn" | "info" | "brand";

const TONES: Record<Tone, string> = {
  neutral: "bg-slate-100 text-slate-700 ring-slate-300",
  good: "bg-emerald-50 text-emerald-800 ring-emerald-300",
  bad: "bg-red-50 text-red-800 ring-red-300",
  warn: "bg-amber-50 text-amber-900 ring-amber-300",
  info: "bg-sky-50 text-sky-900 ring-sky-300",
  brand: "bg-brand-tint text-brand-strong ring-sky-300",
};

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold whitespace-nowrap ring-1 ring-inset ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

/** A pass/fail mark for a proof. */
export function PassBadge({ passed, children }: { passed: boolean; children?: ReactNode }) {
  return (
    <Badge tone={passed ? "good" : "bad"}>
      <span aria-hidden="true">{passed ? "✓" : "✗"}</span>
      {children ?? (passed ? "Pass" : "Fail")}
    </Badge>
  );
}

/** A record id in monospace with a copy button. */
export function RecordId({ id, copy = true }: { id: string; copy?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      <code className="record-id">{id}</code>
      {copy ? <CopyButton value={id} /> : null}
    </span>
  );
}

export function SectionHeading({
  id,
  eyebrow,
  title,
  children,
}: {
  id?: string;
  eyebrow?: string;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
        <h2 id={id} className="text-lg font-semibold text-ink">
          {title}
        </h2>
      </div>
      {children ? <div className="flex flex-wrap items-center gap-2">{children}</div> : null}
    </div>
  );
}

/** A label and its value, stacked. */
export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="kv-label">{label}</dt>
      <dd className="kv-value mt-0.5 break-words">{children}</dd>
    </div>
  );
}

export function PersonName({
  person,
  showId = true,
}: {
  person: { id?: string; name?: string } | null | undefined;
  showId?: boolean;
}) {
  if (!person || (!person.name && !person.id)) return <span className="text-ink-muted">Not known</span>;
  return (
    <span>
      <span className="font-medium">{person.name || "Unnamed"}</span>
      {showId && person.id ? (
        <>
          {" "}
          <code className="record-id">{person.id}</code>
        </>
      ) : null}
    </span>
  );
}

/** Text that comes from records, wrapped and kept as typed. */
export function Prose({ children }: { children: ReactNode }) {
  return <p className="text-sm leading-relaxed text-ink-soft">{children}</p>;
}
