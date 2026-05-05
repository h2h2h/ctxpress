import { create } from "zustand";
import { fetchJson } from "../api/client";
import type { Session, Turn, TurnDetail, HealthResponse } from "../api/types";

interface SessionsState {
  sessions: Session[];
  selectedSessionId: string | null;
  turns: Turn[];
  turnDetail: TurnDetail | null;
  health: HealthResponse | null;

  totalTurns: () => number;
  selectSession: (id: string | null) => void;
  init: () => Promise<void>;
  refreshFromWs: () => void;
}

let _debounceTimer: ReturnType<typeof setTimeout> | null = null;

function scheduleDebounce(fn: () => void, ms: number): void {
  if (_debounceTimer) clearTimeout(_debounceTimer);
  _debounceTimer = setTimeout(fn, ms);
}

async function fetchSessions(): Promise<Session[]> {
  const res = await fetchJson<{ sessions: Session[] }>("/_api/sessions");
  return res.sessions;
}

async function fetchTurns(sessionId: string): Promise<Turn[]> {
  const res = await fetchJson<{
    turns: Turn[];
    has_more: boolean;
  }>(`/_api/sessions/${encodeURIComponent(sessionId)}/turns?limit=50`);
  return res.turns;
}

async function fetchTurnDetail(turnId: string): Promise<TurnDetail | null> {
  try {
    return await fetchJson<TurnDetail>(`/_api/turns/${encodeURIComponent(turnId)}`);
  } catch {
    return null;
  }
}

async function fetchHealth(): Promise<HealthResponse | null> {
  try {
    return await fetchJson<HealthResponse>("/_api/health");
  } catch {
    return null;
  }
}

export const useSessionsStore = create<SessionsState>((set, get) => ({
  sessions: [],
  selectedSessionId: null,
  turns: [],
  turnDetail: null,
  health: null,

  totalTurns: () => get().sessions.reduce((sum, s) => sum + s.turn_count, 0),

  selectSession: (id) => {
    set({ selectedSessionId: id, turns: [], turnDetail: null });
    if (id) {
      fetchTurns(id).then((turns) => {
        set({ turns });
        const latest = turns[turns.length - 1];
        if (latest) {
          fetchTurnDetail(latest.turn_id).then((d) => set({ turnDetail: d }));
        }
      });
    }
  },

  init: async () => {
    const [sessions, health] = await Promise.all([fetchSessions(), fetchHealth()]);
    set({ sessions, health });

    const { selectedSessionId } = get();
    if (!selectedSessionId && sessions.length > 0 && sessions[0]) {
      get().selectSession(sessions[0].session_id);
    } else if (selectedSessionId) {
      const turns = await fetchTurns(selectedSessionId);
      set({ turns });
      const latest = turns[turns.length - 1];
      if (latest) {
        const detail = await fetchTurnDetail(latest.turn_id);
        set({ turnDetail: detail });
      }
    }
  },

  refreshFromWs: () => {
    scheduleDebounce(async () => {
      const { selectedSessionId } = get();
      const [sessions, health] = await Promise.all([fetchSessions(), fetchHealth()]);
      set({ sessions, health });

      const sid =
        selectedSessionId && sessions.some((s) => s.session_id === selectedSessionId)
          ? selectedSessionId
          : sessions[0]?.session_id ?? null;

      if (!sid) {
        set({ selectedSessionId: null, turns: [], turnDetail: null });
        return;
      }

      if (sid !== selectedSessionId) {
        get().selectSession(sid);
        return;
      }

      const turns = await fetchTurns(sid);
      set({ turns });
      const latest = turns[turns.length - 1];
      if (latest) {
        const prev = get().turnDetail;
        if (!prev || prev.turn_id !== latest.turn_id) {
          const detail = await fetchTurnDetail(latest.turn_id);
          set({ turnDetail: detail });
        }
      }
    }, 200);
  },
}));
