import { useState } from "react";
import { useSessionsStore } from "../store/sessions";

function formatCacheHit(ratio: number): string {
  if (ratio <= 0) return "—";
  return `${Math.round(ratio * 100)}%`;
}

function SessionItem({ s, isSelected, onSelect }: {
  s: ReturnType<typeof useSessionsStore.getState>["sessions"][0];
  isSelected: boolean;
  onSelect: () => void;
}) {
  const cacheHit = s.last_turn?.cache_hit_ratio ?? 0;
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`w-full border-b border-border px-3 py-2 text-left transition-colors ${
        isSelected
          ? "bg-surface-hover border-l-2 border-l-text-quaternary"
          : "hover:bg-surface"
      }`}
    >
      <div className="truncate font-mono-display text-xs text-text-secondary">
        {s.model || s.session_id}
      </div>
      <div className="mt-0.5 flex items-center gap-2 text-text-quaternary">
        <span className="font-mono-display text-[10px] tabular-nums">
          {s.turn_count} turn{s.turn_count !== 1 ? "s" : ""}
        </span>
        {cacheHit > 0 && (
          <span className="font-mono-display text-[10px] tabular-nums text-cache-hit">
            {formatCacheHit(cacheHit)} cache
          </span>
        )}
      </div>
      {s.last_turn && (
        <div className="mt-0.5 font-mono-display text-[10px] tabular-nums text-text-quaternary">
          {s.last_turn.input_tokens.toLocaleString()} in · {s.last_turn.output_tokens.toLocaleString()} out
        </div>
      )}
    </button>
  );
}

export default function SessionRail() {
  const { sessions, selectedSessionId, selectSession } = useSessionsStore();
  const [mobileOpen, setMobileOpen] = useState(false);

  const selectedSession = sessions.find((s) => s.session_id === selectedSessionId);

  if (sessions.length === 0) {
    return null;
  }

  return (
    <>
      {/* Mobile: horizontal strip with dropdown */}
      <div className="border-b border-border md:hidden">
        <button
          type="button"
          onClick={() => setMobileOpen((v) => !v)}
          className="flex w-full items-center justify-between px-3 py-2"
        >
          <div className="flex items-center gap-2">
            <span className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
              Session
            </span>
            {selectedSession && (
              <span className="font-mono-display text-xs text-text-secondary">
                {selectedSession.model || selectedSession.session_id}
              </span>
            )}
          </div>
          <span className="font-mono-display text-[10px] text-text-quaternary">
            {mobileOpen ? "▲" : "▼"}
          </span>
        </button>
        {mobileOpen && (
          <div className="border-t border-border">
            {sessions.map((s) => (
              <SessionItem
                key={s.session_id}
                s={s}
                isSelected={selectedSessionId === s.session_id}
                onSelect={() => {
                  selectSession(s.session_id);
                  setMobileOpen(false);
                }}
              />
            ))}
          </div>
        )}
      </div>

      {/* Desktop: sidebar */}
      <aside className="hidden w-60 shrink-0 flex-col border-r border-border bg-bg md:flex">
        <div className="border-b border-border px-3 py-2">
          <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
            Sessions
          </span>
        </div>
        <div className="flex-1 overflow-y-auto">
          <ul>
            {sessions.map((s) => (
              <li key={s.session_id}>
                <SessionItem
                  s={s}
                  isSelected={selectedSessionId === s.session_id}
                  onSelect={() => selectSession(s.session_id)}
                />
              </li>
            ))}
          </ul>
        </div>
      </aside>
    </>
  );
}
