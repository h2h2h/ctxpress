import { useSessionsStore } from "../store/sessions";

function formatUptime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

export default function Header() {
  const health = useSessionsStore((s) => s.health);
  const uptime =
    health && health.uptime_seconds > 0
      ? formatUptime(health.uptime_seconds)
      : "";

  return (
    <header className="flex items-center justify-between border-b border-border px-4 py-1.5">
      <span className="font-mono-display text-xs uppercase tracking-wider text-text-secondary">
        ctxpress
      </span>
      <div className="flex items-center gap-3">
        {uptime && (
          <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
            {uptime}
          </span>
        )}
        <span className="font-mono-display text-[10px] text-text-quaternary">
          v0.1.5
        </span>
      </div>
    </header>
  );
}
