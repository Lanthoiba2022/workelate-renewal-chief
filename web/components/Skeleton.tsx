/** A calm placeholder while the engine answers. */
export function PageSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-live="polite" className="space-y-6">
      <span className="sr-only">{label}</span>
      <div className="space-y-3">
        <div className="h-4 w-40 rounded bg-slate-200 motion-safe:animate-pulse" />
        <div className="h-8 w-2/3 rounded bg-slate-200 motion-safe:animate-pulse" />
      </div>
      <div className="panel h-56 motion-safe:animate-pulse" />
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="panel h-80 motion-safe:animate-pulse" />
        <div className="panel h-80 motion-safe:animate-pulse" />
      </div>
    </div>
  );
}
