import { useEffect, useRef, useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { InspectorMessage, InspectorContentBlock } from "../api/types";

function ContentBlockRow({ block }: { block: InspectorContentBlock }) {
  const [expanded, setExpanded] = useState(false);
  const t = block.type;
  if (t === "text") {
    const text = block.text ?? "";
    if (!text) return null;
    if (text.length <= 300) {
      return <p className="whitespace-pre-wrap break-words text-gray-300">{text}</p>;
    }
    return (
      <div>
        <p className="whitespace-pre-wrap break-words text-gray-300">
          {expanded ? text : text.slice(0, 300)}
          {!expanded && <span className="text-gray-600">...</span>}
        </p>
        <button
          type="button"
          onClick={() => setExpanded((e) => !e)}
          className="text-xs text-blue-400 hover:underline"
        >
          {expanded ? "collapse" : "expand"}
        </button>
      </div>
    );
  }
  if (t === "tool_use") {
    return (
      <div className="rounded border border-gray-700 bg-gray-800/50 px-2 py-1 text-xs">
        <span className="text-yellow-400">tool_use:</span>{" "}
        <span className="text-white">{block.name}</span>
        {block.input !== undefined && (
          <pre className="mt-1 max-h-40 overflow-auto text-gray-400">
            {typeof block.input === "string"
              ? block.input
              : JSON.stringify(block.input, null, 2)}
          </pre>
        )}
      </div>
    );
  }
  if (t === "tool_result") {
    return (
      <div className="rounded border border-gray-700 bg-gray-800/50 px-2 py-1 text-xs">
        <span className="text-green-400">tool_result:</span>{" "}
        <span className="text-gray-400">{block.tool_use_id}</span>
        {block.content && (
          <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-gray-400">
            {typeof block.content === "string"
              ? block.content
              : JSON.stringify(block.content, null, 2)}
          </pre>
        )}
      </div>
    );
  }
  return (
    <pre className="max-h-40 overflow-auto text-xs text-gray-400">
      {JSON.stringify(block, null, 2)}
    </pre>
  );
}

function MessageRow({ msg, isCurrent }: { msg: InspectorMessage; isCurrent: boolean }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="border-b border-gray-800 py-1.5">
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex min-w-0 w-full items-start gap-2 text-left text-sm"
      >
        <span className="w-6 shrink-0 text-gray-600">
          [{String(msg.index + 1).padStart(2, "0")}]
        </span>
        <span className="w-20 shrink-0 text-gray-400">{msg.role}</span>
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-gray-300">
          {expanded ? null : msg.preview || "(empty)"}
        </span>
        <span className="shrink-0 text-xs">
          {msg.cache_control && <span className="text-green-400">cached</span>}
          {isCurrent && <span className="ml-1 text-blue-400">&larr; current</span>}
        </span>
      </button>
      {expanded && (
        <div className="mt-1 space-y-1 pl-8">
          {msg.blocks.map((b, i) => (
            <ContentBlockRow key={i} block={b} />
          ))}
          <details className="text-xs text-gray-500">
            <summary className="cursor-pointer hover:text-gray-400">raw JSON</summary>
            <pre className="mt-1 max-h-60 overflow-auto">
              {JSON.stringify(msg.raw, null, 2)}
            </pre>
          </details>
        </div>
      )}
    </div>
  );
}

type Tab = "structured" | "raw";

export default function Inspector() {
  const {
    inspectorTurnId,
    inspectorMessages,
    inspectorLoading,
    inspectorError,
    closeInspector,
  } = useSessionsStore();

  const overlayRef = useRef<HTMLDivElement>(null);
  const [tab, setTab] = useState<Tab>("structured");

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") closeInspector();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [closeInspector]);

  useEffect(() => {
    setTab("structured");
  }, [inspectorTurnId]);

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
          <div className="flex items-center gap-3">
            <div className="flex rounded border border-gray-700 text-xs">
              <button
                type="button"
                onClick={() => setTab("structured")}
                className={`px-2 py-0.5 ${tab === "structured" ? "bg-gray-700 text-white" : "text-gray-400"}`}
              >
                Structured
              </button>
              <button
                type="button"
                onClick={() => setTab("raw")}
                className={`px-2 py-0.5 ${tab === "raw" ? "bg-gray-700 text-white" : "text-gray-400"}`}
              >
                Raw
              </button>
            </div>
            <button
              type="button"
              onClick={closeInspector}
              className="text-gray-400 hover:text-white"
            >
              Esc
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3">
          {inspectorLoading && <p className="text-sm text-gray-400">Loading...</p>}
          {inspectorError && <p className="text-sm text-red-400">{inspectorError}</p>}
          {inspectorMessages && (
            <>
              {tab === "structured" && (
                <>
                  {inspectorMessages.system.tokens > 0 &&
                    inspectorMessages.system.blocks.length > 0 && (
                      <section className="mb-4">
                        <h4 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-500">
                          System Prompt ({inspectorMessages.system.tokens.toLocaleString()}{" "}
                          tokens)
                        </h4>
                        {inspectorMessages.system.blocks.map((b) => (
                          <div key={b.index}>
                            <p className="whitespace-pre-wrap break-words text-sm text-gray-300">
                              {b.text}
                            </p>
                            {b.cache_control && (
                              <span className="text-xs text-green-400">[cache]</span>
                            )}
                          </div>
                        ))}
                      </section>
                    )}

                  {inspectorMessages.tools.length > 0 && (
                    <section className="mb-4">
                      <h4 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-500">
                        Tools ({inspectorMessages.tools.length})
                      </h4>
                      <ul className="space-y-0.5 text-sm">
                        {inspectorMessages.tools.map((t) => (
                          <li key={t.name} className="flex items-center gap-2 text-gray-400">
                            <span>{t.name}</span>
                            <span className="text-xs text-gray-600">
                              {t.tokens.toLocaleString()} tok
                            </span>
                            {t.is_mcp && (
                              <span className="text-xs text-purple-400">MCP</span>
                            )}
                            {t.cache_control && (
                              <span className="text-xs text-green-400">[cache]</span>
                            )}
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
              {tab === "raw" && (
                <pre className="max-h-[70vh] overflow-auto text-xs text-gray-300">
                  {inspectorMessages.raw_request
                    ? JSON.stringify(inspectorMessages.raw_request, null, 2)
                    : "(no raw request available)"}
                </pre>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
