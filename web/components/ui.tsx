import type { ReactNode } from "react";

import { CopyButton } from "./CopyButton";

export type Tone = "neutral" | "good" | "bad" | "warn" | "info" | "brand";

const TONES: Record<Tone, string> = {
  neutral: "bg-slate-100 text-slate-700",
  good: "bg-emerald-50 text-emerald-800",
  bad: "bg-red-50 text-red-800",
  warn: "bg-amber-50 text-amber-900",
  info: "bg-sky-50 text-sky-900",
  brand: "bg-brand-tint text-brand-strong",
};

const DOTS: Record<Tone, string> = {
  neutral: "bg-slate-400",
  good: "bg-emerald-600",
  bad: "bg-red-600",
  warn: "bg-amber-500",
  info: "bg-sky-600",
  brand: "bg-brand",
};

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium whitespace-nowrap ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

/** A small coloured dot; the text beside it always says the same thing. */
export function Dot({ tone = "neutral" }: { tone?: Tone }) {
  return <span aria-hidden="true" className={`inline-block h-2 w-2 shrink-0 rounded-full ${DOTS[tone]}`} />;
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
        <h2 id={id} className="text-base font-semibold text-ink">
          {title}
        </h2>
      </div>
      {children ? <div className="flex flex-wrap items-center gap-2">{children}</div> : null}
    </div>
  );
}

/**
 * A closed-by-default section: the title and a one-line hint stay visible,
 * the detail opens on demand.
 */
export function Disclosure({
  title,
  hint,
  open = false,
  children,
}: {
  title: string;
  hint?: ReactNode;
  open?: boolean;
  children: ReactNode;
}) {
  return (
    <details className="group border-t border-line first-of-type:border-t-0" open={open}>
      <summary className="flex items-center justify-between gap-3 py-3.5 hover:text-ink">
        <span className="flex items-center gap-2 text-sm font-medium text-ink">
          <span aria-hidden="true" className="chevron">
            ›
          </span>
          {title}
        </span>
        {hint ? <span className="text-right text-xs text-ink-muted">{hint}</span> : null}
      </summary>
      <div className="pb-5 pl-5">{children}</div>
    </details>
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

/** A label and its value on one line, for short fact lists. */
export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 py-2">
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="ml-auto min-w-0 text-right text-sm break-words text-ink">{children}</dd>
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
