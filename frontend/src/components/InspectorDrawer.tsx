import { useEffect, useRef, useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { InspectorFocus } from "../App";
import type { InspectorMessage, InspectorContentBlock } from "../api/types";

function ContentBlockRow({ block }: { block: InspectorContentBlock }) {
  const [expanded, setExpanded] = useState(false);
  const t = block.type;
  if (t === "text") {
    const text = block.text ?? "";
    if (!text) return null;
    if (text.length <= 300) {
      return <p className="whitespace-pre-wrap break-words text-text-secondary text-xs">{text}</p>;
    }
    return (
      <div>
        <p className="whitespace-pre-wrap break-words text-text-secondary text-xs">
          {expanded ? text : text.slice(0, 300)}
          {!expanded && <span className="text-text-quaternary">...</span>}
        </p>
        <button
          type="button"
          onClick={() => setExpanded((e) => !e)}
          className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary hover:text-text-tertiary"
        >
          {expanded ? "collapse" : "expand"}
        </button>
      </div>
    );
  }
  if (t === "tool_use") {
    return (
      <div className="border border-border bg-surface px-2 py-1 text-xs">
        <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
          tool_use:
        </span>{" "}
        <span className="text-text-primary">{block.name}</span>
        {block.input !== undefined && (
          <pre className="mt-1 max-h-40 overflow-auto text-text-tertiary">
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
      <div className="border border-border bg-surface px-2 py-1 text-xs">
        <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
          tool_result:
        </span>{" "}
        <span className="text-text-tertiary">{block.tool_use_id}</span>
        {block.content && (
          <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-text-tertiary">
            {typeof block.content === "string"
              ? block.content
              : JSON.stringify(block.content, null, 2)}
          </pre>
        )}
      </div>
    );
  }
  return (
    <pre className="max-h-40 overflow-auto text-xs text-text-tertiary">
      {JSON.stringify(block, null, 2)}
    </pre>
  );
}

function MessageRow({ msg, isCurrent }: { msg: InspectorMessage; isCurrent: boolean }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="border-b border-border py-1.5">
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex min-w-0 w-full items-start gap-1.5 text-left text-xs"
      >
        <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
          {String(msg.index + 1).padStart(2, "0")}
        </span>
        <span className="w-14 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
          {msg.role}
        </span>
        <span className="min-w-0 flex-1 truncate text-text-secondary">
          {expanded ? null : msg.preview || "(empty)"}
        </span>
        <span className="flex shrink-0 items-center gap-1 text-[10px]">
          {msg.cache_control && (
            <span className="font-mono-display uppercase text-cache-hit">cached</span>
          )}
          {isCurrent && (
            <span className="font-mono-display uppercase text-composition-current">current</span>
          )}
        </span>
      </button>
      {expanded && (
        <div className="mt-1 space-y-1 pl-6">
          {msg.tokens > 0 && (
            <div className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
              {msg.tokens.toLocaleString()} tokens
            </div>
          )}
          {msg.blocks.map((b, i) => (
            <ContentBlockRow key={i} block={b} />
          ))}
          <details className="text-xs">
            <summary className="cursor-pointer font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary hover:text-text-tertiary">
              raw JSON
            </summary>
            <pre className="mt-1 max-h-60 overflow-auto text-text-tertiary">
              {JSON.stringify(msg.raw, null, 2)}
            </pre>
          </details>
        </div>
      )}
    </div>
  );
}

type Tab = "structured" | "raw";

const FOCUS_SECTION_MAP: Record<string, string> = {
  system: "inspector-system",
  tools: "inspector-tools",
  messages: "inspector-messages",
  cache: "inspector-cache",
};

export default function InspectorDrawer({
  focus,
  onFocusDone,
}: {
  focus: InspectorFocus;
  onFocusDone: () => void;
}) {
  const {
    inspectorTurnId,
    inspectorTurnDetail,
    inspectorMessages,
    inspectorLoading,
    inspectorError,
    closeInspector,
  } = useSessionsStore();

  const [tab, setTab] = useState<Tab>("structured");
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setTab("structured");
  }, [inspectorTurnId]);

  useEffect(() => {
    if (!focus || !inspectorMessages) return;
    const sectionId = FOCUS_SECTION_MAP[focus];
    if (!sectionId) return;
    requestAnimationFrame(() => {
      const el = document.getElementById(sectionId);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "start" });
        onFocusDone();
      }
    });
  }, [focus, inspectorMessages, onFocusDone]);

  if (!inspectorTurnId) return null;

  return (
    <>
      <div
        className="fixed inset-0 z-40 bg-black/40 lg:hidden"
        onClick={closeInspector}
      />
      <aside className="fixed bottom-0 right-0 top-0 z-50 flex w-full flex-col border-l border-border bg-bg md:w-[50vw] lg:static lg:z-auto lg:w-[400px] lg:shrink-0">
        <div className="flex items-center justify-between border-b border-border px-3 py-2">
          <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
            Inspector &middot; {inspectorTurnId.slice(0, 12)}
          </span>
          <div className="flex items-center gap-2">
            <div className="flex border border-border text-[10px]">
              <button
                type="button"
                onClick={() => setTab("structured")}
                className={`px-2 py-0.5 font-mono-display uppercase tracking-wider ${
                  tab === "structured" ? "bg-surface-hover text-text-primary" : "text-text-quaternary"
                }`}
              >
                Structured
              </button>
              <button
                type="button"
                onClick={() => setTab("raw")}
                className={`px-2 py-0.5 font-mono-display uppercase tracking-wider ${
                  tab === "raw" ? "bg-surface-hover text-text-primary" : "text-text-quaternary"
                }`}
              >
                Raw
              </button>
            </div>
            <button
              type="button"
              onClick={closeInspector}
              className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary hover:text-text-tertiary"
            >
              Esc
            </button>
          </div>
        </div>

        <div ref={scrollRef} className="flex-1 overflow-y-auto px-3 py-2">
          {inspectorLoading && (
            <p className="font-mono-display text-[10px] uppercase text-text-quaternary">
              Loading...
            </p>
          )}
          {inspectorError && <p className="text-xs text-cache-fresh">{inspectorError}</p>}
          {inspectorMessages && (
            <>
              {tab === "structured" && (
                <>
                  {inspectorMessages.system.tokens > 0 &&
                    inspectorMessages.system.blocks.length > 0 && (
                      <section id="inspector-system" className="mb-4">
                        <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                          System ({inspectorMessages.system.tokens.toLocaleString()} tok)
                        </div>
                        <div className="mt-1 space-y-1">
                          {inspectorMessages.system.blocks.map((b) => (
                            <div key={b.index}>
                              <p className="whitespace-pre-wrap break-words text-xs text-text-secondary">
                                {b.text}
                              </p>
                              {b.cache_control && (
                                <span className="font-mono-display text-[10px] uppercase text-cache-hit">
                                  [cache]
                                </span>
                              )}
                            </div>
                          ))}
                        </div>
                      </section>
                    )}

                  {inspectorMessages.tools.length > 0 && (
                    <section id="inspector-tools" className="mb-4">
                      <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                        Tools ({inspectorMessages.tools.length})
                      </div>
                      <ul className="mt-1 space-y-0.5">
                        {inspectorMessages.tools.map((t) => (
                          <li key={t.name} className="flex items-center gap-2 text-xs">
                            <span className="text-text-secondary">{t.name}</span>
                            <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
                              {t.tokens.toLocaleString()} tok
                            </span>
                            {t.is_mcp && (
                              <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
                                MCP
                              </span>
                            )}
                            {t.cache_control && (
                              <span className="font-mono-display text-[10px] uppercase text-cache-hit">
                                [cache]
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  <section id="inspector-cache" className="mb-4">
                    <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                      Cache
                    </div>
                    <div className="mt-1 space-y-1 text-xs">
                      <div className="flex items-center gap-2">
                        <span className="inline-block h-1.5 w-1.5 bg-cache-hit" />
                        <span className="text-text-tertiary">Hit</span>
                        <span className="font-mono-display tabular-nums text-text-primary">
                          {inspectorTurnDetail
                            ? inspectorTurnDetail.usage.cache_read_input_tokens.toLocaleString()
                            : "—"}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="inline-block h-1.5 w-1.5 bg-cache-create" />
                        <span className="text-text-tertiary">Create</span>
                        <span className="font-mono-display tabular-nums text-text-primary">
                          {inspectorTurnDetail
                            ? inspectorTurnDetail.usage.cache_creation_input_tokens.toLocaleString()
                            : "—"}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="inline-block h-1.5 w-1.5 bg-cache-fresh" />
                        <span className="text-text-tertiary">Fresh</span>
                        <span className="font-mono-display tabular-nums text-text-primary">
                          {inspectorTurnDetail
                            ? inspectorTurnDetail.usage.input_tokens.toLocaleString()
                            : "—"}
                        </span>
                      </div>
                    </div>
                  </section>

                  <section id="inspector-messages">
                    <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                      Messages ({inspectorMessages.messages.length})
                    </div>
                    {inspectorMessages.messages.length === 0 ? (
                      <p className="py-2 font-mono-display text-[10px] uppercase text-text-quaternary">
                        No messages
                      </p>
                    ) : (
                      <div className="mt-1">
                        {inspectorMessages.messages.map((m) => (
                          <MessageRow
                            key={m.index}
                            msg={m}
                            isCurrent={m.index === inspectorMessages.current_message_index}
                          />
                        ))}
                      </div>
                    )}
                  </section>
                </>
              )}
              {tab === "raw" && (
                <pre className="max-h-[70vh] overflow-auto text-xs text-text-tertiary">
                  {inspectorMessages.raw_request
                    ? JSON.stringify(inspectorMessages.raw_request, null, 2)
                    : "(no raw request available)"}
                </pre>
              )}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
