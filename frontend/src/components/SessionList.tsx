import { useSessionsStore } from "../store/sessions";

export default function SessionList() {
  const { sessions, selectedSessionId, selectSession } = useSessionsStore();

  return (
    <aside className="w-64 shrink-0 border-r border-gray-800 p-3">
      <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-gray-500">
        Sessions
      </h2>
      {sessions.length === 0 ? (
        <p className="text-sm text-gray-600">No sessions yet</p>
      ) : (
        <ul className="space-y-1">
          {sessions.map((s) => (
            <li key={s.session_id}>
              <button
                type="button"
                onClick={() => selectSession(s.session_id)}
                className={`w-full rounded px-2 py-1.5 text-left text-sm ${
                  selectedSessionId === s.session_id
                    ? "bg-gray-800 text-white"
                    : "text-gray-400 hover:bg-gray-900 hover:text-gray-200"
                }`}
              >
                <span className="block truncate">{s.session_id}</span>
                <span className="block text-xs text-gray-600">
                  {s.turn_count} turn{s.turn_count !== 1 ? "s" : ""}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
