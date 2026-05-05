import { useEffect, useRef, useState } from "react";
import { useSessionsStore } from "../store/sessions";

function MessageRow({
  msg,
  isCurrent,
}: {
  msg: { index: number; role: string; preview: string; content: string; cache_control: boolean | null };
  isCurrent: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const isLong = msg.content.length > 200;

  return (
    <div className="border-b border-gray-800 py-1.5">
      <button
        type="button"
        onClick={() => isLong && setExpanded((e) => !e)}
        className="flex min-w-0 w-full items-start gap-2 text-left text-sm"
      >
        <span className="w-6 shrink-0 text-gray-600">
          [{String(msg.index + 1).padStart(2, "0")}]
        </span>
        <span className="w-20 shrink-0 text-gray-400">{msg.role}</span>
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-gray-300">
          {expanded ? msg.content : msg.preview}
          {!expanded && isLong && (
            <span className="text-gray-600">...</span>
          )}
        </span>
        <span className="shrink-0 text-xs">
          {msg.cache_control ? (
            <span className="text-green-400">cached</span>
          ) : null}
          {isCurrent && (
            <span className="ml-1 text-blue-400">&larr; current</span>
          )}
        </span>
      </button>
    </div>
  );
}

export default function Inspector() {
  const {
    inspectorTurnId,
    inspectorMessages,
    inspectorLoading,
    inspectorError,
    closeInspector,
  } = useSessionsStore();

  const overlayRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") closeInspector();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [closeInspector]);

  if (!inspectorTurnId) return null;

  return (
    <div
      ref={overlayRef}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60"
      onClick={(e) => {
        if (e.target === overlayRef.current) closeInspector();
      }}
    >
      <div className="relative flex max-h-[85vh] w-full max-w-3xl flex-col rounded-lg border border-gray-700 bg-gray-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-gray-700 px-4 py-3">
          <span className="text-sm font-semibold text-white">
            Inspector &middot; {inspectorTurnId.slice(0, 12)}
          </span>
          <button
            type="button"
            onClick={closeInspector}
            className="text-gray-400 hover:text-white"
          >
            Esc
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3">
          {inspectorLoading && (
            <p className="text-sm text-gray-400">Loading...</p>
          )}
          {inspectorError && (
            <p className="text-sm text-red-400">{inspectorError}</p>
          )}
          {inspectorMessages && (
            <>
              {inspectorMessages.system.tokens > 0 && (
                <section className="mb-4">
                  <h4 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-500">
                    System Prompt ({inspectorMessages.system.tokens.toLocaleString()}{" "}
                    tokens)
                    {inspectorMessages.system.cache_control && (
                      <span className="ml-2 text-green-400">[cache]</span>
                    )}
                  </h4>
                  <p className="text-sm text-gray-300">
                    {inspectorMessages.system.preview || "(empty)"}
                  </p>
                </section>
              )}

              {inspectorMessages.tools.length > 0 && (
                <section className="mb-4">
                  <h4 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-500">
                    Tools ({inspectorMessages.tools.length})
                  </h4>
                  <ul className="text-sm text-gray-400">
                    {inspectorMessages.tools.map((t, i) => (
                      <li key={i}>
                        {typeof t === "object" && t !== null && "name" in t
                          ? String((t as Record<string, unknown>).name)
                          : String(t)}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              <section>
                <h4 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-500">
                  Messages ({inspectorMessages.messages.length})
                </h4>
                {inspectorMessages.messages.length === 0 ? (
                  <p className="text-sm text-gray-600">No messages</p>
                ) : (
                  inspectorMessages.messages.map((m) => (
                    <MessageRow
                      key={m.index}
                      msg={m}
                      isCurrent={m.index === inspectorMessages.current_message_index}
                    />
                  ))
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
