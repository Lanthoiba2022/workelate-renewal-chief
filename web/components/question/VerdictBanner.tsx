import type { ExplainGranted } from "@/lib/types";

interface Style {
  box: string;
  icon: string;
  mark: string;
}

const UNKNOWN: Style = { box: "border-slate-300 bg-slate-100 text-slate-900", icon: "bg-slate-600", mark: "?" };

const STYLES: Record<string, Style> = {
  not_reserved: { box: "border-red-300 bg-red-50 text-red-900", icon: "bg-red-700", mark: "!" },
  window_missed: { box: "border-red-400 bg-red-100 text-red-950", icon: "bg-red-900", mark: "✗" },
  reserved: { box: "border-emerald-300 bg-emerald-50 text-emerald-950", icon: "bg-emerald-700", mark: "✓" },
  unknown: UNKNOWN,
};

/** Where the buses stand, in the engine's own headline. */
export function VerdictBanner({ data }: { data: ExplainGranted }) {
  const { verdict } = data;
  const style = STYLES[verdict.status] ?? UNKNOWN;
  return (
    <section
      aria-labelledby="verdict-heading"
      className={`flex flex-col gap-3 rounded-xl border-2 p-5 sm:flex-row sm:items-center ${style.box}`}
    >
      <span
        aria-hidden="true"
        className={`grid h-12 w-12 shrink-0 place-items-center rounded-full text-2xl font-black text-white ${style.icon}`}
      >
        {style.mark}
      </span>
      <div className="min-w-0">
        <p className="text-xs font-semibold tracking-wider uppercase opacity-80">The buses</p>
        <h2 id="verdict-heading" className="text-2xl font-black tracking-tight sm:text-3xl">
          {verdict.headline}
        </h2>
        <p className="mt-1 max-w-4xl text-[0.9375rem] leading-relaxed">{verdict.summary}</p>
      </div>
    </section>
  );
}
