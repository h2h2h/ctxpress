const PLACEHOLDER = [
  { label: "System prompt", tokens: 0, pct: 0 },
  { label: "Tool definitions", tokens: 0, pct: 0 },
  { label: "History (0 msg)", tokens: 0, pct: 0 },
  { label: "Current message", tokens: 0, pct: 0 },
];

export default function CompositionPanel() {
  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-500">
        Composition
      </h3>
      <div className="space-y-1.5">
        {PLACEHOLDER.map((row) => (
          <div key={row.label} className="flex items-center gap-2 text-sm">
            <span className="w-36 truncate text-gray-400">{row.label}</span>
            <div className="flex-1">
              <div className="h-1.5 rounded bg-gray-800">
                <div
                  className="h-full rounded bg-emerald-500"
                  style={{ width: `${row.pct}%` }}
                />
              </div>
            </div>
            <span className="w-16 text-right text-gray-500">
              {row.tokens.toLocaleString()}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
