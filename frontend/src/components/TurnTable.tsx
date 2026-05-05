import { useSessionsStore } from "../store/sessions";

const COLS = [
  "#",
  "Time",
  "Model",
  "In",
  "Out",
  "Cache hit %",
] as const;

function formatTime(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString();
}

export default function TurnTable() {
  const { turns, openInspector } = useSessionsStore();

  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-500">
        Recent Turns
      </h3>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-gray-800 text-left text-xs text-gray-500">
              {COLS.map((c) => (
                <th key={c} className="px-2 py-1.5 font-medium">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {turns.length === 0 ? (
              <tr>
                <td
                  colSpan={COLS.length}
                  className="px-2 py-4 text-center text-gray-600"
                >
                  No turns yet
                </td>
              </tr>
            ) : (
              turns.map((t) => (
                <tr
                  key={t.turn_id}
                  onClick={() => openInspector(t.turn_id)}
                  className="cursor-pointer border-b border-gray-900 hover:bg-gray-900"
                >
                  <td className="px-2 py-1.5 text-gray-400">{t.turn_index}</td>
                  <td className="px-2 py-1.5 text-gray-400">
                    {formatTime(t.timestamp)}
                  </td>
                  <td className="px-2 py-1.5 text-gray-200">{t.model}</td>
                  <td className="px-2 py-1.5 text-gray-400">
                    {t.input_tokens.toLocaleString()}
                  </td>
                  <td className="px-2 py-1.5 text-gray-400">
                    {t.output_tokens.toLocaleString()}
                  </td>
                  <td className="px-2 py-1.5 text-gray-400">
                    {(t.cache_hit_ratio * 100).toFixed(1)}%
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
