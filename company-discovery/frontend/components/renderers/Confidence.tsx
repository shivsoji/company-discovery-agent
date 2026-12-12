export default function Confidence({ value }: { value?: number }) {
  if (value === undefined) return null;
  const pct = Math.round(value * 100);
  const low = value < 0.7;
  return (
    <div className="mt-3 flex items-center gap-2">
      <div className="h-1 w-24 overflow-hidden rounded-full bg-ink-200">
        <div
          className={`h-full rounded-full ${low ? "bg-[var(--color-warn)]" : "bg-ah-500"}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className={`font-mono text-[10px] tracking-wide ${low ? "text-[var(--color-warn)]" : "text-ink-400"}`}>
        CONFIDENCE {pct}%
      </span>
    </div>
  );
}
