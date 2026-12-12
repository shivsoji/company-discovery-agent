export default function ResultTable({ data }: { data?: { columns: string[]; rows: (string | number)[][] } }) {
  if (!data?.rows?.length) return null;
  return (
    <div className="mt-3 overflow-x-auto rounded-lg border border-ink-200">
      <table className="w-full text-left text-xs">
        <thead className="bg-ink-100 text-ink-600">
          <tr>{data.columns.map((c) => <th key={c} className="px-3 py-2 font-medium">{c}</th>)}</tr>
        </thead>
        <tbody>
          {data.rows.map((r, i) => (
            <tr key={i} className={i % 2 ? "bg-ink-50" : "bg-white"}>
              {r.map((cell, j) => <td key={j} className="px-3 py-2 text-ink-700">{cell}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
