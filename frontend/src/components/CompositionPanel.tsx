import { useSessionsStore } from "../store/sessions";

interface Row {
  label: string;
  tokens: number;
  pct: number;
}

export default function CompositionPanel() {
  const detail = useSessionsStore((s) => s.turnDetail);

  const a = detail?.analysis;
  const total = a?.total_tokens ?? 0;

  const rows: Row[] = [
    {
      label: "System prompt",
      tokens: a?.system_tokens ?? 0,
      pct: total > 0 ? (a?.system_tokens ?? 0) / total : 0,
    },
    {
      label: "Tool definitions",
      tokens: a?.tool_definitions_tokens ?? 0,
      pct: total > 0 ? (a?.tool_definitions_tokens ?? 0) / total : 0,
    },
    {
      label: `History${a?.history_message_count != null ? ` (${a.history_message_count} msg)` : ""}`,
      tokens: a?.history_messages_tokens ?? 0,
      pct: total > 0 ? (a?.history_messages_tokens ?? 0) / total : 0,
    },
    {
      label: "Current message",
      tokens: a?.current_message_tokens ?? 0,
      pct: total > 0 ? (a?.current_message_tokens ?? 0) / total : 0,
    },
  ];

  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-500">
        Composition
      </h3>
      <div className="space-y-1.5">
        {rows.map((row) => (
          <div key={row.label} className="flex items-center gap-2 text-sm">
            <span className="w-36 truncate text-gray-400">{row.label}</span>
            <div className="flex-1">
              <div className="h-1.5 rounded bg-gray-800">
                <div
                  className="h-full rounded bg-emerald-500"
                  style={{ width: `${Math.min(row.pct * 100, 100)}%` }}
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
