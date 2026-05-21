import { useEffect, useRef, useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { InspectorFocus } from "../App";
import type {
  InspectorMessage,
  InspectorContentBlock,
  InspectorSystemBlock,
  InspectorTool,
  AtomEntry,
  AppliedRecipeRef,
  InspectorMessageDiff,
  PipelineAssemblyItem,
  TurnContextInspectorResponse,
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

type ContextViewMode = "original" | "rewritten";

function MessageRow({
  msg,
  isCurrent,
  diff,
  viewMode,
}: {
  msg: InspectorMessage;
  isCurrent: boolean;
  diff?: InspectorMessageDiff;
  viewMode: ContextViewMode;
}) {
  const [expanded, setExpanded] = useState(false);
  const changed = diff?.changed === true;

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
          {diff && changed && (
            <span className="font-mono-display uppercase text-composition-current">
              {diff.level}
            </span>
          )}
          {diff && changed && (
            <span className="font-mono-display tabular-nums text-text-quaternary">
              {diff.original_tokens.toLocaleString()}t → {diff.rewritten_tokens.toLocaleString()}t
            </span>
          )}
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
          {diff && changed && (
            <div className="font-mono-display text-[10px] uppercase tracking-wider text-composition-current">
              {viewMode === "rewritten"
                ? `Rewritten upstream as ${diff.level}`
                : `Applied as ${diff.level} in upstream request`}
            </div>
          )}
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

type Tab = "structured" | "assembly" | "raw";

const FOCUS_SECTION_MAP: Record<string, string> = {
  system: "inspector-system",
  tools: "inspector-tools",
  messages: "inspector-messages",
};

function recipeStatusLabel(recipe: AppliedRecipeRef): string {
  if (recipe.apply_status === "fallback_transparent") return "fallback original";
  if (recipe.apply_status === "applied" && recipe.source === "hitl_user") return "HITL applied";
  if (recipe.apply_status === "applied" && recipe.source === "hitl_fallback") return "timeout auto";
  if (recipe.apply_status === "applied" && recipe.source === "auto") return "auto applied";
  return `${recipe.source} · ${recipe.apply_status}`;
}

function numberValue(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function textValue(value: unknown, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  return String(value);
}

function ReadOnlyAssemblyView({
  inspector,
}: {
  inspector: TurnContextInspectorResponse | null;
}) {
  const trace = inspector?.pipeline_trace;
  const assembly = trace?.assembly;
  const retrieval = trace?.retrieval;
  const materialization = trace?.materialization;

  if (!trace || !assembly) {
    return (
      <section className="text-xs">
        <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
          Assembly
        </div>
        <p className="mt-2 text-text-quaternary">
          No assembly trace is available for this request yet.
        </p>
      </section>
    );
  }

  const items = assembly.items ?? [];
  const selected = items.filter((item) => item.depth !== "omit");
  const budget = assembly.budget ?? {};
  const availableTokens = numberValue(budget.available_tokens);
  const selectedTokens = numberValue(assembly.selected_tokens);
  const budgetRatio =
    availableTokens > 0 ? Math.min(1, selectedTokens / availableTokens) : 0;
  const materializedStatus = materialization?.status ?? "none";

  return (
    <section className="text-xs">
      <div className="border-b border-border pb-2">
        <div className="flex items-baseline gap-2">
          <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
            Read-only Assembly
          </span>
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            {assembly.status ?? "unknown"}
          </span>
          <span className="flex-1" />
          <span className="font-mono-display text-[10px] uppercase text-composition-current">
            locked
          </span>
        </div>
        <div className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            plan
          </span>
          <span className="truncate text-text-secondary">{assembly.plan_id ?? "none"}</span>
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            mode
          </span>
          <span className="text-text-secondary">{assembly.mode ?? "—"}</span>
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            retrieval
          </span>
          <span className="text-text-secondary">
            {numberValue(retrieval?.retrieved_event_count).toLocaleString()} events ·{" "}
            {numberValue(retrieval?.candidate_card_count).toLocaleString()} cards
          </span>
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            selected
          </span>
          <span className="text-text-secondary">
            {selected.length.toLocaleString()}/{items.length.toLocaleString()} cards ·{" "}
            {selectedTokens.toLocaleString()} tok
          </span>
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            materialize
          </span>
          <span className="text-text-secondary">
            {materializedStatus} · {textValue(materialization?.materialized_payload_id, "no payload")}
          </span>
        </div>
        <div className="mt-2 h-1.5 w-full overflow-hidden bg-surface">
          <div
            className="h-full bg-composition-current"
            style={{ width: `${Math.round(budgetRatio * 100)}%` }}
          />
        </div>
      </div>

      <div className="mt-3">
        <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
          Cards
        </div>
        {items.length === 0 ? (
          <p className="mt-2 text-text-quaternary">
            {assembly.reason ?? "No selected assembly cards."}
          </p>
        ) : (
          <div className="mt-1">
            {items.map((item, index) => (
              <AssemblyItemRow key={`${item.card_id ?? index}-${index}`} item={item} />
            ))}
          </div>
        )}
      </div>

      {assembly.decision_trace && assembly.decision_trace.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary hover:text-text-tertiary">
            decision trace
          </summary>
          <pre className="mt-1 max-h-60 overflow-auto text-text-tertiary">
            {JSON.stringify(assembly.decision_trace, null, 2)}
          </pre>
        </details>
      )}
    </section>
  );
}

function AssemblyItemRow({ item }: { item: PipelineAssemblyItem }) {
  const omitted = item.depth === "omit";
  return (
    <div className={`border-b border-border py-1.5 ${omitted ? "opacity-55" : ""}`}>
      <div className="flex min-w-0 items-baseline gap-1.5">
        <span className="w-16 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
          {item.card_kind ?? "card"}
        </span>
        <span className="min-w-0 flex-1 truncate text-text-secondary">
          {item.card_id ?? "(unknown card)"}
        </span>
        <span className="font-mono-display text-[10px] uppercase text-composition-current">
          {item.depth ?? "—"}
        </span>
        <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
          {item.placement ?? "—"}
        </span>
        <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
          {numberValue(item.token_cost).toLocaleString()}t
        </span>
      </div>
      {item.reason && (
        <p className="mt-0.5 truncate pl-16 text-[11px] text-text-quaternary">
          {item.reason}
        </p>
      )}
    </div>
  );
}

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
    inspectorContext,
    inspectorAtoms,
    inspectorLoading,
    inspectorError,
    closeInspector,
  } = useSessionsStore();

  const [tab, setTab] = useState<Tab>("structured");
  const [contextView, setContextView] = useState<ContextViewMode>("original");
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setTab("structured");
    setContextView("original");
  }, [inspectorTurnId]);

  useEffect(() => {
    if (!inspectorMessages) return;
    const canDefaultToRewritten =
      inspectorMessages.applied_recipe?.apply_status === "applied" &&
      Boolean(inspectorMessages.rewritten_request) &&
      Boolean(inspectorMessages.rewritten_view);
    setContextView(canDefaultToRewritten ? "rewritten" : "original");
  }, [
    inspectorMessages?.turn_id,
    inspectorMessages?.applied_recipe?.recipe_id,
    inspectorMessages?.applied_recipe?.apply_status,
    inspectorMessages?.rewritten_request,
  ]);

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
  const canShowRewritten =
    inspectorMessages?.applied_recipe?.apply_status === "applied" &&
    Boolean(inspectorMessages.rewritten_request) &&
    Boolean(inspectorMessages.rewritten_view);
  const activeContext =
    contextView === "rewritten" && canShowRewritten && inspectorMessages?.rewritten_view
      ? inspectorMessages.rewritten_view
      : inspectorMessages;
  const activeViewMode: ContextViewMode =
    contextView === "rewritten" && canShowRewritten ? "rewritten" : "original";
  const rawReq = activeContext?.raw_request;
  const messageDiffByIndex = new Map(
    (inspectorMessages?.message_diffs ?? []).map((d) => [d.message_index, d]),
  );
  const appliedRecipe = inspectorMessages?.applied_recipe;
  const rewriteDiff = inspectorMessages?.rewrite_diff;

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
                onClick={() => setTab("assembly")}
                className={`px-2 py-0.5 font-mono-display uppercase tracking-wider ${
                  tab === "assembly" ? "bg-surface-hover text-text-primary" : "text-text-quaternary"
                }`}
              >
                Assembly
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
              {appliedRecipe && (
                <section className="mb-3 border border-border bg-surface px-2 py-2 text-xs">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-tertiary">
                        {recipeStatusLabel(appliedRecipe)}
                      </div>
                      {appliedRecipe.apply_status === "fallback_transparent" ? (
                        <p className="mt-1 text-text-secondary">
                          Upstream received the original request. No rewritten payload was sent.
                        </p>
                      ) : rewriteDiff ? (
                        <p className="mt-1 text-text-secondary">
                          {appliedRecipe.changed_atoms.length.toLocaleString()} atoms changed ·{" "}
                          {rewriteDiff.original_tokens.toLocaleString()}t →{" "}
                          {rewriteDiff.rewritten_tokens.toLocaleString()}t (-
                          {rewriteDiff.estimated_tokens_saved.toLocaleString()}t)
                        </p>
                      ) : (
                        <p className="mt-1 text-text-secondary">
                          Recipe was applied, but the rewritten view could not be rebuilt.
                        </p>
                      )}
                      {inspectorMessages.rewrite_error && (
                        <p className="mt-1 text-cache-fresh">
                          {inspectorMessages.rewrite_error.message}
                        </p>
                      )}
                      <p className="mt-1 truncate font-mono-display text-[10px] text-text-quaternary">
                        {appliedRecipe.recipe_id} · {appliedRecipe.source} ·{" "}
                        {appliedRecipe.apply_status}
                      </p>
                    </div>
                    <div className="flex shrink-0 border border-border text-[10px]">
                      <button
                        type="button"
                        onClick={() => setContextView("original")}
                        className={`px-2 py-0.5 font-mono-display uppercase tracking-wider ${
                          activeViewMode === "original"
                            ? "bg-surface-hover text-text-primary"
                            : "text-text-quaternary"
                        }`}
                      >
                        Original
                      </button>
                      <button
                        type="button"
                        onClick={() => canShowRewritten && setContextView("rewritten")}
                        disabled={!canShowRewritten}
                        className={`px-2 py-0.5 font-mono-display uppercase tracking-wider ${
                          activeViewMode === "rewritten"
                            ? "bg-surface-hover text-text-primary"
                            : canShowRewritten
                              ? "text-text-quaternary"
                              : "cursor-not-allowed text-text-quaternary opacity-50"
                        }`}
                      >
                        Rewritten
                      </button>
                    </div>
                  </div>
                </section>
              )}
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

                  {activeContext &&
                    activeContext.system.tokens > 0 &&
                    activeContext.system.blocks.length > 0 && (
                      <section id="inspector-system" className="mb-4">
                        <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                          System ({activeContext.system.tokens.toLocaleString()} tok)
                        </div>
                        <div className="mt-1">
                          {activeContext.system.blocks.map((b) => (
                            <SystemBlockRow key={`${inspectorTurnId}-sys-${b.index}`} block={b} />
                          ))}
                        </div>
                      </section>
                    )}

                  {activeContext && activeContext.tools.length > 0 && (
                    <section id="inspector-tools" className="mb-4">
                      <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                        Tools ({activeContext.tools.length})
                      </div>
                      <div className="mt-1">
                        {activeContext.tools.map((t) => (
                          <ToolRow key={`${inspectorTurnId}-tool-${t.name}`} tool={t} />
                        ))}
                      </div>
                    </section>
                  )}

                  {activeContext && <section id="inspector-messages">
                    <div className="font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                      Messages ({activeContext.messages.length})
                    </div>
                    {activeContext.messages.length === 0 ? (
                      <p className="py-2 font-mono-display text-[10px] uppercase text-text-quaternary">
                        No messages
                      </p>
                    ) : (
                      <div className="mt-1">
                        {activeContext.messages.map((m) => (
                          <MessageRow
                            key={`${inspectorTurnId}-msg-${m.index}`}
                            msg={m}
                            isCurrent={m.index === activeContext.current_message_index}
                            diff={messageDiffByIndex.get(m.index)}
                            viewMode={activeViewMode}
                          />
                        ))}
                      </div>
                    )}
                  </section>}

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
              {tab === "assembly" && (
                <ReadOnlyAssemblyView inspector={inspectorContext} />
              )}
              {tab === "raw" && (
                <>
                  <div className="mb-1 font-mono-display text-[10px] uppercase tracking-widest text-text-quaternary">
                    {activeViewMode === "rewritten" ? "Rewritten request JSON" : "Original request JSON"}
                  </div>
                  <pre className="max-h-[70vh] overflow-auto text-xs text-text-tertiary">
                    {rawReq
                    ? JSON.stringify(rawReq, null, 2)
                    : "(no raw request available)"}
                  </pre>
                </>
              )}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
