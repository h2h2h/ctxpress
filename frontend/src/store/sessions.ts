import { create } from "zustand";
import { fetchJson } from "../api/client";
import type {
  Session,
  Conversation,
  Turn,
  TurnDetail,
  TurnMessagesResponse,
  AtomsResponse,
  WorkspaceResponse,
  HealthResponse,
} from "../api/types";

interface SessionsState {
  sessions: Session[];
  conversations: Conversation[];
  selectedConversationId: string | null;
  selectedSessionId: string | null;
  turns: Turn[];
  turnDetail: TurnDetail | null;
  health: HealthResponse | null;

  inspectorTurnId: string | null;
  inspectorTurnDetail: TurnDetail | null;
  inspectorMessages: TurnMessagesResponse | null;
  inspectorAtoms: AtomsResponse | null;
  inspectorLoading: boolean;
  inspectorError: string | null;

  workspace: WorkspaceResponse | null;

  totalTurns: () => number;
  selectConversation: (id: string) => void;
  selectConversationSession: (conversationId: string, sessionId: string) => void;
  selectSession: (id: string | null) => void;
  deleteConversation: (id: string) => Promise<void>;
  init: () => Promise<void>;
  refreshFromWs: () => void;
  openInspector: (turnId: string) => void;
  closeInspector: () => void;
}

let _debounceTimer: ReturnType<typeof setTimeout> | null = null;
let _inspectorSeq = 0;

function scheduleDebounce(fn: () => void, ms: number): void {
  if (_debounceTimer) clearTimeout(_debounceTimer);
  _debounceTimer = setTimeout(fn, ms);
}

async function fetchConversations(): Promise<Conversation[]> {
  const res = await fetchJson<{ conversations: Conversation[] }>("/_api/conversations");
  return res.conversations;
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

async function fetchTurnMessages(
  turnId: string,
): Promise<TurnMessagesResponse | null> {
  try {
    return await fetchJson<TurnMessagesResponse>(
      `/_api/turns/${encodeURIComponent(turnId)}/messages`,
    );
  } catch {
    return null;
  }
}

async function fetchTurnAtoms(
  turnId: string,
): Promise<AtomsResponse | null> {
  try {
    return await fetchJson<AtomsResponse>(
      `/_api/turns/${encodeURIComponent(turnId)}/atoms`,
    );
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

async function fetchWorkspace(
  conversationId: string,
  sessionId?: string,
): Promise<WorkspaceResponse | null> {
  try {
    let url = `/_api/conversations/${encodeURIComponent(conversationId)}/workspace`;
    if (sessionId) {
      url += `?session_id=${encodeURIComponent(sessionId)}`;
    }
    return await fetchJson<WorkspaceResponse>(url);
  } catch {
    return null;
  }
}

export const useSessionsStore = create<SessionsState>((set, get) => ({
  sessions: [],
  conversations: [],
  selectedConversationId: null,
  selectedSessionId: null,
  turns: [],
  turnDetail: null,
  health: null,

  inspectorTurnId: null,
  inspectorTurnDetail: null,
  inspectorMessages: null,
  inspectorAtoms: null,
  inspectorLoading: false,
  inspectorError: null,

  workspace: null,

  totalTurns: () => get().sessions.reduce((sum, s) => sum + s.turn_count, 0),

  selectConversation: (id) => {
    const conv = get().conversations.find((c) => c.conversation_id === id);
    if (!conv) return;
    const sessionId = conv.primary_session_id;
    set({ selectedConversationId: id, selectedSessionId: sessionId, turns: [], turnDetail: null, workspace: null });
    fetchTurns(sessionId).then((turns) => {
      set({ turns });
      const latest = turns[turns.length - 1];
      if (latest) {
        fetchTurnDetail(latest.turn_id).then((d) => set({ turnDetail: d }));
      }
      const { inspectorTurnId } = get();
      if (inspectorTurnId && latest) {
        get().openInspector(latest.turn_id);
      }
    });
    fetchWorkspace(id, sessionId).then((ws) => {
      if (get().selectedConversationId === id && get().selectedSessionId === sessionId) {
        set({ workspace: ws });
      }
    });
  },

  selectConversationSession: (convId, sessionId) => {
    set({ selectedConversationId: convId, selectedSessionId: sessionId, turns: [], turnDetail: null, workspace: null });
    fetchTurns(sessionId).then((turns) => {
      set({ turns });
      const latest = turns[turns.length - 1];
      if (latest) {
        fetchTurnDetail(latest.turn_id).then((d) => set({ turnDetail: d }));
      }
      const { inspectorTurnId } = get();
      if (inspectorTurnId && latest) {
        get().openInspector(latest.turn_id);
      }
    });
    fetchWorkspace(convId, sessionId).then((ws) => {
      if (get().selectedConversationId === convId && get().selectedSessionId === sessionId) {
        set({ workspace: ws });
      }
    });
  },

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

  deleteConversation: async (id) => {
    const res = await fetch(`/_api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!res.ok) throw new Error(`delete conversation: ${res.status}`);

    const { selectedConversationId, inspectorTurnId } = get();
    if (selectedConversationId === id) {
      set({
        selectedConversationId: null,
        selectedSessionId: null,
        turns: [],
        turnDetail: null,
        workspace: null,
      });
      if (inspectorTurnId) {
        get().closeInspector();
      }
    }

    const conversations = await fetchConversations();
    set({ conversations });

    if (selectedConversationId === id && conversations.length > 0 && conversations[0]) {
      get().selectConversation(conversations[0].conversation_id);
    }
  },

  init: async () => {
    const [conversations, sessions, health] = await Promise.all([
      fetchConversations(),
      fetchSessions(),
      fetchHealth(),
    ]);
    set({ conversations, sessions, health });

    const { selectedConversationId } = get();
    if (!selectedConversationId && conversations.length > 0 && conversations[0]) {
      get().selectConversation(conversations[0].conversation_id);
    } else if (selectedConversationId) {
      const conv = conversations.find((c) => c.conversation_id === selectedConversationId);
      if (conv) {
        const sid = conv.primary_session_id;
        set({ selectedSessionId: sid });
        const turns = await fetchTurns(sid);
        set({ turns });
        const latest = turns[turns.length - 1];
        if (latest) {
          const detail = await fetchTurnDetail(latest.turn_id);
          set({ turnDetail: detail });
        }
      }
    }
  },

  refreshFromWs: () => {
    scheduleDebounce(async () => {
      const [conversations, sessions, health] = await Promise.all([
        fetchConversations(),
        fetchSessions(),
        fetchHealth(),
      ]);
      set({ conversations, sessions, health });

      const { selectedConversationId, selectedSessionId } = get();
      const conv = conversations.find((c) => c.conversation_id === selectedConversationId);
      if (!conv) {
        if (conversations.length > 0 && conversations[0]) {
          get().selectConversation(conversations[0].conversation_id);
        } else {
          set({ selectedConversationId: null, selectedSessionId: null, turns: [], turnDetail: null, workspace: null });
        }
        return;
      }

      const stillValid = selectedSessionId && conv.session_ids.includes(selectedSessionId);
      const sid = stillValid ? selectedSessionId : conv.primary_session_id;
      if (sid !== selectedSessionId) {
        set({ selectedSessionId: sid, turns: [], turnDetail: null });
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

      const ws = await fetchWorkspace(selectedConversationId!, stillValid ? selectedSessionId! : sid);
      if (get().selectedConversationId === selectedConversationId && get().selectedSessionId === sid) {
        set({ workspace: ws });
      }
    }, 200);
  },

  openInspector: (turnId) => {
    const seq = ++_inspectorSeq;
    set({
      inspectorTurnId: turnId,
      inspectorTurnDetail: null,
      inspectorMessages: null,
      inspectorAtoms: null,
      inspectorLoading: true,
      inspectorError: null,
    });
    fetchTurnDetail(turnId).then((detail) => {
      if (seq !== _inspectorSeq) return;
      if (detail) set({ inspectorTurnDetail: detail });
    });
    fetchTurnMessages(turnId).then((data) => {
      if (seq !== _inspectorSeq) return;
      if (data) {
        set({ inspectorMessages: data, inspectorLoading: false });
      } else {
        set({ inspectorLoading: false, inspectorError: "Failed to load messages" });
      }
    });
    fetchTurnAtoms(turnId).then((data) => {
      if (seq !== _inspectorSeq) return;
      if (data) set({ inspectorAtoms: data });
    });
  },

  closeInspector: () => {
    _inspectorSeq++;
    set({
      inspectorTurnId: null,
      inspectorTurnDetail: null,
      inspectorMessages: null,
      inspectorAtoms: null,
      inspectorLoading: false,
      inspectorError: null,
    });
  },
}));
