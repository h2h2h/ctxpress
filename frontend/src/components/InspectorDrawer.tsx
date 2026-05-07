import { useEffect, useRef, useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { InspectorFocus } from "../App";
import type {
  InspectorMessage,
  InspectorContentBlock,
  InspectorSystemBlock,
  InspectorTool,
  AtomEntry,
} from "../api/types";

const PREVIEW_LEN = 150;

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

function SystemBlockRow({ block }: { block: InspectorSystemBlock }) {
  const [expanded, setExpanded] = useState(false);
  const text = block.text;
  const isLong = text.length > PREVIEW_LEN;

  return (
    <div className="border-b border-border py-1">
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex min-w-0 w-full items-start gap-2 text-left text-xs"
      >
        <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
          {String(block.index + 1).padStart(2, "0")}
        </span>
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-text-secondary">
          {isLong ? text.slice(0, PREVIEW_LEN) + "..." : text}
        </span>
        <span className="flex shrink-0 items-center gap-1 text-[10px]">
          <span className="font-mono-display tabular-nums text-text-quaternary">
            {block.tokens.toLocaleString()}t
          </span>
          {block.cache_control && (
            <span className="font-mono-display uppercase text-cache-hit">cached</span>
          )}
        </span>
      </button>
      {isLong && expanded && (
        <div className="mt-1 pl-6">
          <p className="min-w-0 whitespace-pre-wrap break-words text-text-secondary">{text}</p>
        </div>
      )}
    </div>
  );
}

function getToolDescription(raw: Record<string, unknown> | undefined): string | null {
  if (!raw) return null;
  if (typeof raw.description === "string") return raw.description;
  const fn = raw.function;
  if (typeof fn === "object" && fn !== null && typeof (fn as Record<string, unknown>).description === "string") {
    return (fn as Record<string, unknown>).description as string;
  }
  return null;
}

function getToolSchema(raw: Record<string, unknown> | undefined): unknown {
  if (!raw) return null;
  if (raw.input_schema != null) return raw.input_schema;
  const fn = raw.function;
  if (typeof fn === "object" && fn !== null) return (fn as Record<string, unknown>).parameters ?? null;
  return null;
}

function ToolRow({ tool }: { tool: InspectorTool }) {
  const [expanded, setExpanded] = useState(false);
  const desc = getToolDescription(tool.raw);

  return (
    <div className="border-b border-border py-1">
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex min-w-0 w-full items-start gap-2 text-left text-xs"
      >
        <span className="text-text-secondary">{tool.name}</span>
        {desc && !expanded && (
          <span className="min-w-0 flex-1 truncate text-text-quaternary">
            {desc.length > 80 ? desc.slice(0, 80) + "..." : desc}
          </span>
        )}
        {!desc && <span className="flex-1" />}
        <span className="flex shrink-0 items-center gap-1 text-[10px]">
          <span className="font-mono-display tabular-nums text-text-quaternary">
            {tool.tokens.toLocaleString()}t
          </span>
          {tool.is_mcp && (
            <span className="font-mono-display uppercase text-text-quaternary">MCP</span>
          )}
          {tool.cache_control && (
            <span className="font-mono-display uppercase text-cache-hit">cached</span>
          )}
        </span>
      </button>
      {expanded && (
        <div className="mt-1 space-y-1 pl-4 text-xs">
          {desc && (
            <div>
              <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
                Description
              </span>
              <p className="mt-0.5 whitespace-pre-wrap break-words text-text-secondary">{desc}</p>
            </div>
          )}
          {getToolSchema(tool.raw) != null && (
            <div>
              <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
                Schema
              </span>
              <pre className="mt-0.5 max-h-40 overflow-auto text-text-tertiary">
                {JSON.stringify(getToolSchema(tool.raw), null, 2)}
              </pre>
            </div>
          )}
          <details>
            <summary className="cursor-pointer font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary hover:text-text-tertiary">
              raw JSON
            </summary>
            <pre className="mt-1 max-h-60 overflow-auto text-text-tertiary">
              {JSON.stringify(tool.raw, null, 2)}
            </pre>
          </details>
        </div>
      )}
    </div>
  );
}

const KIND_LABELS: Record<string, string> = {
  SYSTEM_PROMPT: "sys",
  TOOLS_DEF: "tools",
  USER_MSG: "user",
  ASSISTANT_MSG: "asst",
  TOOL_USE_CLUSTER: "tool",
  FILE_READ_CLUSTER: "read",
  GREP_CLUSTER: "grep",
  OTHER: "other",
};

function AtomRow({ atom }: { atom: AtomEntry }) {
  const label = KIND_LABELS[atom.kind] ?? atom.kind;
  return (
    <div className="flex items-baseline gap-1.5 border-b border-border py-0.5 text-xs">
      <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {String(atom.position + 1).padStart(2, "0")}
      </span>
      <span className="w-10 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
        {label}
      </span>
      <span className="min-w-0 flex-1 truncate text-text-secondary">
        {atom.summary_l1 || "(empty)"}
      </span>
      <span className="flex shrink-0 items-center gap-1 text-[10px]">
        {atom.protected && (
          <span className="font-mono-display uppercase text-composition-current">prot</span>
        )}
        <span className="font-mono-display text-text-quaternary">
          {atom.available_levels.map((l) => l.replace("_", "").slice(0, 2)).join(" ")}
        </span>
        <span className="font-mono-display tabular-nums text-text-quaternary">
          {atom.tokens.toLocaleString()}t
        </span>
      </span>
    </div>
  );
}

type Tab = "structured" | "raw";

const FOCUS_SECTION_MAP: Record<string, string> = {
  system: "inspector-system",
  tools: "inspector-tools",
  messages: "inspector-messages",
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
    inspectorMessages,
    inspectorAtoms,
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

  useEffect(() => {
    if (!inspectorTurnId) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeInspector();
      }
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, [inspectorTurnId, closeInspector]);

  if (!inspectorTurnId) return null;

  const metadata = inspectorMessages?.metadata;
  const rawReq = inspectorMessages?.raw_request;

  const requestFields: { label: string; value: string }[] = [];
  if (metadata) {
    requestFields.push({ label: "model", value: metadata.model || "—" });
    requestFields.push({ label: "format", value: metadata.format || "—" });
    requestFields.push({ label: "stream", value: String(metadata.stream) });
  }
  if (rawReq) {
    if (rawReq.max_tokens != null) requestFields.push({ label: "max_tokens", value: String(rawReq.max_tokens) });
    if (rawReq.temperature != null) requestFields.push({ label: "temperature", value: String(rawReq.temperature) });
    if (rawReq.tool_choice != null) requestFields.push({ label: "tool_choice", value: typeof rawReq.tool_choice === "object" ? JSON.stringify(rawReq.tool_choice) : String(rawReq.tool_choice) });
    if (rawReq.stream_options != null) requestFields.push({ label: "stream_options", value: JSON.stringify(rawReq.stream_options) });
  }

  return (
    <>
      <div
        className="fixed inset-0 z-40 bg-black/40 lg:hidden"
        onClick={closeInspector}
      />
      <aside
        className="fixed bottom-0 right-0 top-0 z-50 flex w-full flex-col border-l border-border bg-bg md:w-[50vw] lg:static lg:z-auto lg:w-[400px] lg:shrink-0"
      >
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
                  <section id="inspector-request" className="mb-4">
                    <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                      Request
                    </div>
                    <div className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
                      {requestFields.map((f) => (
                        <span key={f.label} className="contents">
                          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
                            {f.label}
                          </span>
                          <span className="text-text-secondary">{f.value}</span>
                        </span>
                      ))}
                    </div>
                  </section>

                  {inspectorMessages.system.tokens > 0 &&
                    inspectorMessages.system.blocks.length > 0 && (
                      <section id="inspector-system" className="mb-4">
                        <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                          System ({inspectorMessages.system.tokens.toLocaleString()} tok)
                        </div>
                        <div className="mt-1">
                          {inspectorMessages.system.blocks.map((b) => (
                            <SystemBlockRow key={`${inspectorTurnId}-sys-${b.index}`} block={b} />
                          ))}
                        </div>
                      </section>
                    )}

                  {inspectorMessages.tools.length > 0 && (
                    <section id="inspector-tools" className="mb-4">
                      <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                        Tools ({inspectorMessages.tools.length})
                      </div>
                      <div className="mt-1">
                        {inspectorMessages.tools.map((t) => (
                          <ToolRow key={`${inspectorTurnId}-tool-${t.name}`} tool={t} />
                        ))}
                      </div>
                    </section>
                  )}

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
                            key={`${inspectorTurnId}-msg-${m.index}`}
                            msg={m}
                            isCurrent={m.index === inspectorMessages.current_message_index}
                          />
                        ))}
                      </div>
                    )}
                  </section>

                  {inspectorAtoms && inspectorAtoms.atoms.length > 0 && (
                    <section id="inspector-atoms" className="mt-4">
                      <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                        Atoms ({inspectorAtoms.totals.atom_count} · {inspectorAtoms.totals.total_tokens.toLocaleString()} tok)
                      </div>
                      <div className="mt-1">
                        {inspectorAtoms.atoms.map((a) => (
                          <AtomRow key={a.atom_id} atom={a} />
                        ))}
                      </div>
                    </section>
                  )}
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
