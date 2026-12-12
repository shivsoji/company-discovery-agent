export default function RawJson({ data }: { data?: unknown }) {
  if (data === undefined) return null;
  return (
    <details className="mt-3">
      <summary className="cursor-pointer font-mono text-[10px] tracking-widest text-ink-400 hover:text-ah-600">
        RAW OUTPUT
      </summary>
      <pre className="mt-2 overflow-x-auto rounded-lg bg-ink-900 p-3 font-mono text-[11px] leading-relaxed text-ink-100">
        {JSON.stringify(data, null, 2)}
      </pre>
    </details>
  );
}
