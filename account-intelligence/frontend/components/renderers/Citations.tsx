import type { Citation } from "@/lib/types";

export default function Citations({ items }: { items?: Citation[] }) {
  if (!items?.length) return null;
  return (
    <div className="mt-3 space-y-1.5 border-l-2 border-ah-200 pl-3">
      <p className="font-mono text-[10px] tracking-widest text-ink-400">SOURCES</p>
      {items.map((c, i) => (
        <p key={i} className="text-xs leading-relaxed text-ink-600">
          <span className="font-medium text-ah-700">{c.doc_id}</span>
          {c.section ? <span className="text-ink-500"> · {c.section}</span> : null}
          {c.snippet ? <span className="block text-ink-400 italic">{c.snippet}</span> : null}
        </p>
      ))}
    </div>
  );
}
