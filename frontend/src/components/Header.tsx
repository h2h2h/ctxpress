import { useSessionsStore } from "../store/sessions";

function formatUptime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

export default function Header() {
  const sessions = useSessionsStore((s) => s.sessions);
  const totalTurns = useSessionsStore((s) => s.totalTurns());
  const health = useSessionsStore((s) => s.health);

  const uptime =
    health && health.uptime_seconds > 0
      ? formatUptime(health.uptime_seconds)
      : "";

  return (
    <header className="flex items-center justify-between border-b border-gray-800 px-4 py-2 text-sm">
      <div className="flex items-center gap-3">
        <span className="font-semibold text-white">ctxpress · monitor</span>
        <span className="text-gray-500">|</span>
        <span className="text-gray-400">
          Sessions: <span className="text-gray-200">{sessions.length}</span>
        </span>
        <span className="text-gray-400">
          Turns: <span className="text-gray-200">{totalTurns}</span>
        </span>
        {uptime && <span className="text-gray-400">{uptime}</span>}
      </div>
      <span className="text-gray-500">v0.1.5</span>
    </header>
  );
}
