import { create } from "zustand";
import type { Session, Turn } from "../api/types";

interface SessionsState {
  sessions: Session[];
  selectedSessionId: string | null;
  turns: Turn[];
  selectSession: (id: string | null) => void;
  setSessions: (sessions: Session[]) => void;
  setTurns: (turns: Turn[]) => void;
}

export const useSessionsStore = create<SessionsState>((set) => ({
  sessions: [],
  selectedSessionId: null,
  turns: [],
  selectSession: (id) => set({ selectedSessionId: id, turns: [] }),
  setSessions: (sessions) => set({ sessions }),
  setTurns: (turns) => set({ turns }),
}));
