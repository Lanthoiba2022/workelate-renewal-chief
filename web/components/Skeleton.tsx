/** A calm placeholder while the engine answers. */
export function PageSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-live="polite" className="space-y-6">
      <span className="sr-only">{label}</span>
      <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
        <div className="panel h-36 motion-safe:animate-pulse" />
        <div className="h-36 rounded-xl bg-slate-300 motion-safe:animate-pulse" />
      </div>
      <div className="h-24 rounded-xl bg-slate-200 motion-safe:animate-pulse" />
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="panel h-96 motion-safe:animate-pulse" />
        <div className="panel h-96 motion-safe:animate-pulse" />
      </div>
      <p aria-hidden="true" className="text-center text-sm text-ink-muted">
        {label}
      </p>
    </div>
  );
}
