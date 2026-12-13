/**
 * A horizontal bar drawn with SVG attributes, so no inline style is needed
 * under the strict Content-Security-Policy. `fraction` is 0..1 of the track.
 */
export function Bar({
  fraction,
  className = "fill-slate-500",
  height = "h-3",
  minVisible = 0.01,
}: {
  fraction: number;
  className?: string;
  height?: string;
  minVisible?: number;
}) {
  const clamped = Number.isFinite(fraction) ? Math.min(1, Math.max(0, fraction)) : 0;
  const width = clamped === 0 ? 0 : Math.max(clamped, minVisible) * 100;
  return (
    <div className={`w-full overflow-hidden rounded-sm bg-slate-100 ${height}`} aria-hidden="true">
      <svg viewBox="0 0 100 10" preserveAspectRatio="none" className="block h-full w-full" focusable="false">
        <rect x="0" y="0" width={width} height="10" className={className} />
      </svg>
    </div>
  );
}
