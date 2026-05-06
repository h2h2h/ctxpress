import { useSessionsStore } from "../store/sessions";

function formatTime(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export default function TurnTimeline() {
  const { turns, openInspector, turnDetail } = useSessionsStore();

  return (
    <section>
      <div className="border-b border-border py-2">
        <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
          Turns
        </span>
      </div>
      {turns.length === 0 ? (
        <p className="py-4 font-mono-display text-[10px] uppercase text-text-quaternary">
          No turns yet
        </p>
      ) : (
        <div className="overflow-y-auto">
          {turns.map((t) => {
            const isActive = turnDetail?.turn_id === t.turn_id;
            return (
              <button
                key={t.turn_id}
                type="button"
                onClick={() => openInspector(t.turn_id)}
                className={`flex w-full items-center gap-2 border-b border-border px-1 py-1.5 text-left transition-colors ${
                  isActive
                    ? "bg-surface-hover"
                    : "hover:bg-surface"
                }`}
              >
                <span className="w-6 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
                  {String(t.turn_index).padStart(2, "0")}
                </span>
                <span className="w-14 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
                  {formatTime(t.timestamp)}
                </span>
                <span className="min-w-0 flex-1 truncate font-mono-display text-[10px] text-text-secondary">
                  {t.model}
                </span>
                <span className="shrink-0 font-mono-display text-[10px] tabular-nums text-text-tertiary">
                  {(t.input_tokens + t.output_tokens).toLocaleString()}
                </span>
                {t.cache_hit_ratio > 0 && (
                  <span className="shrink-0 font-mono-display text-[10px] tabular-nums text-cache-hit">
                    {Math.round(t.cache_hit_ratio * 100)}%
                  </span>
                )}
                <span
                  className={`h-1 w-1 shrink-0 rounded-full ${
                    t.status_code >= 200 && t.status_code < 300
                      ? "bg-cache-hit"
                      : "bg-cache-fresh"
                  }`}
                />
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
