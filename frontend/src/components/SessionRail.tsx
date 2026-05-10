import { useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { Conversation, ConversationSession } from "../api/types";

function formatCacheHit(ratio: number): string {
  if (ratio <= 0) return "—";
  return `${Math.round(ratio * 100)}%`;
}

function formatStartTime(epochSec: number): string {
  const d = new Date(epochSec * 1000);
  const now = new Date();
  const isToday =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();

  if (isToday) {
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  }
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) +
    " " +
    d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
}

function fullLocalTime(epochSec: number): string {
  return new Date(epochSec * 1000).toLocaleString();
}

function kindLabel(kind: string): string {
  switch (kind) {
    case "main": return "main";
    case "auxiliary": return "aux";
    case "normal": return "chat";
    default: return "unknown";
  }
}

function AuxSessionRow({ cs, isActive, onSelect }: {
  cs: ConversationSession;
  isActive: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`flex w-full items-center gap-2 border-b border-border px-3 py-1 text-left transition-colors ${
        isActive ? "bg-surface-hover" : "hover:bg-surface"
      }`}
    >
      <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
        {kindLabel(cs.request_kind)}
      </span>
      <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {cs.turn_count}t
      </span>
      <span
        className="font-mono-display text-[10px] tabular-nums text-text-quaternary"
        title={fullLocalTime(cs.first_seen)}
      >
        {formatStartTime(cs.first_seen)}
      </span>
    </button>
  );
}

function ConversationItem({ conv, isSelected, onSelect, activeSessionId, onSelectSession, onDelete }: {
  conv: Conversation;
  isSelected: boolean;
  onSelect: () => void;
  activeSessionId: string | null;
  onSelectSession: (sessionId: string) => void;
  onDelete: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const cacheHit = conv.last_turn?.cache_hit_ratio ?? 0;
  const detailSessions = conv.sessions.filter(
    (s) => s.session_id !== conv.primary_session_id,
  );
  const hasDetails = detailSessions.length > 0;

  return (
    <div className="group border-b border-border">
      <div
        className={`flex items-start px-3 py-2 transition-colors ${
          isSelected
            ? "bg-surface-hover border-l-2 border-l-text-quaternary"
            : "hover:bg-surface"
        }`}
      >
        <button
          type="button"
          onClick={onSelect}
          className="min-w-0 flex-1 text-left"
        >
          <div className="flex items-center justify-between">
            <span className="truncate font-mono-display text-xs text-text-secondary">
              {conv.model || conv.conversation_id}
            </span>
          </div>
          <div className="mt-0.5 flex items-center gap-2 text-text-quaternary">
            <span className="font-mono-display text-[10px] tabular-nums">
              {conv.total_turns} turn{conv.total_turns !== 1 ? "s" : ""}
            </span>
            {cacheHit > 0 && (
              <span className="font-mono-display text-[10px] tabular-nums text-cache-hit">
                {formatCacheHit(cacheHit)} cache
              </span>
            )}
            <span
              className="font-mono-display text-[10px] tabular-nums"
              title={fullLocalTime(conv.first_seen)}
            >
              {formatStartTime(conv.first_seen)}
            </span>
          </div>
          {conv.last_turn && (
            <div className="mt-0.5 font-mono-display text-[10px] tabular-nums text-text-quaternary">
              {conv.last_turn.input_tokens.toLocaleString()} in · {conv.last_turn.output_tokens.toLocaleString()} out
            </div>
          )}
        </button>
        <div className="ml-2 flex shrink-0 items-start gap-1">
          {hasDetails && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              className="font-mono-display text-[10px] uppercase text-text-quaternary hover:text-text-tertiary"
              title={`${detailSessions.length} additional session${detailSessions.length > 1 ? "s" : ""}`}
            >
              {expanded ? "▲" : `${detailSessions.length} more`}
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              if (window.confirm("Delete local ctxpress record? This does not affect upstream model or client data.")) {
                onDelete();
              }
            }}
            className="font-mono-display text-[10px] text-text-quaternary opacity-100 md:opacity-0 md:group-hover:opacity-100 focus:opacity-100 hover:text-red-400"
            title="Delete conversation"
            aria-label="Delete conversation"
          >
            del
          </button>
        </div>
      </div>
      {hasDetails && expanded && (
        <div className="border-t border-border">
          {detailSessions.map((cs) => (
            <AuxSessionRow
              key={cs.session_id}
              cs={cs}
              isActive={activeSessionId === cs.session_id}
              onSelect={() => onSelectSession(cs.session_id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export default function SessionRail() {
  const { conversations, selectedConversationId, selectedSessionId, selectConversation, selectConversationSession, deleteConversation } = useSessionsStore();
  const [mobileOpen, setMobileOpen] = useState(false);

  const selectedConv = conversations.find((c) => c.conversation_id === selectedConversationId);

  if (conversations.length === 0) {
    return null;
  }

  return (
    <>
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
            {selectedConv && (
              <span className="font-mono-display text-xs text-text-secondary">
                {selectedConv.model || selectedConv.conversation_id}
              </span>
            )}
          </div>
          <span className="font-mono-display text-[10px] text-text-quaternary">
            {mobileOpen ? "▲" : "▼"}
          </span>
        </button>
        {mobileOpen && (
          <div className="border-t border-border">
            {conversations.map((conv) => (
              <ConversationItem
                key={conv.conversation_id}
                conv={conv}
                isSelected={selectedConversationId === conv.conversation_id}
                onSelect={() => {
                  selectConversation(conv.conversation_id);
                  setMobileOpen(false);
                }}
                activeSessionId={selectedSessionId}
                onSelectSession={(sid) => {
                  selectConversationSession(conv.conversation_id, sid);
                  setMobileOpen(false);
                }}
                onDelete={() => {
                  deleteConversation(conv.conversation_id);
                  setMobileOpen(false);
                }}
              />
            ))}
          </div>
        )}
      </div>

      <aside className="hidden w-60 shrink-0 flex-col border-r border-border bg-bg md:flex">
        <div className="border-b border-border px-3 py-2">
          <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
            Sessions
          </span>
        </div>
        <div className="flex-1 overflow-y-auto">
          {conversations.map((conv) => (
            <ConversationItem
              key={conv.conversation_id}
              conv={conv}
              isSelected={selectedConversationId === conv.conversation_id}
              onSelect={() => selectConversation(conv.conversation_id)}
              activeSessionId={selectedSessionId}
              onSelectSession={(sid) => selectConversationSession(conv.conversation_id, sid)}
              onDelete={() => deleteConversation(conv.conversation_id)}
            />
          ))}
        </div>
      </aside>
    </>
  );
}
