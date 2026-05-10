import { useEffect, useMemo, useState } from "react";
import type {
  AtomEntry,
  CacheRiskEntry,
  ContentDiffEntry,
  LevelName,
  PendingDetailResponse,
  PendingPreviewResponse,
  ProposalDiffEntry,
  SegmentEntry,
  SummaryStatusEntry,
} from "../api/types";
import { previewPending } from "../api/hitl";
import { usePendingStore } from "../store/pending";
import LevelControl, { LEVEL_OPTIONS } from "./LevelControl";

const LEVEL_BY_KEY: Record<string, LevelName> = {
  "0": "L0_METADATA",
  "1": "L1_PREVIEW",
  "2": "L2_SUMMARY",
  "3": "L3_FULL",
  "4": "L4_STUB",
};

const DRAFT_VERSION = 1;

interface PendingDraft {
  version: number;
  levels: Record<string, LevelName>;
  pinnedAtoms: string[];
  savedAt: number;
}

function draftKey(requestId: string): string {
  return `ctxpress:hitl:draft:${requestId}`;
}

function readDraft(requestId: string): PendingDraft | null {
  try {
    const raw = window.localStorage.getItem(draftKey(requestId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PendingDraft;
    if (parsed.version !== DRAFT_VERSION || !parsed.levels) return null;
    const validLevels = new Set(LEVEL_OPTIONS);
    const levels: Record<string, LevelName> = {};
    for (const [atomId, level] of Object.entries(parsed.levels)) {
      if (validLevels.has(level)) levels[atomId] = level;
    }
    return {
      version: DRAFT_VERSION,
      levels,
      pinnedAtoms: Array.isArray(parsed.pinnedAtoms) ? parsed.pinnedAtoms : [],
      savedAt: parsed.savedAt || Date.now(),
    };
  } catch {
    return null;
  }
}

function writeDraft(
  requestId: string,
  levels: Record<string, LevelName>,
  pinnedAtoms: Set<string>,
) {
  try {
    const draft: PendingDraft = {
      version: DRAFT_VERSION,
      levels,
      pinnedAtoms: [...pinnedAtoms],
      savedAt: Date.now(),
    };
    window.localStorage.setItem(draftKey(requestId), JSON.stringify(draft));
  } catch {
    // Local draft persistence is best-effort and must never block release.
  }
}

function clearDraft(requestId: string) {
  try {
    window.localStorage.removeItem(draftKey(requestId));
  } catch {
    // Ignore storage failures.
  }
}

function ignoreShortcutTarget(target: EventTarget | null, key: string): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName.toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return true;
  return tag === "button" && (key === "Enter" || key === " ");
}

function l2Reason(atom: AtomEntry, status?: SummaryStatusEntry): string | undefined {
  if (atom.available_levels.includes("L2_SUMMARY")) return undefined;
  if (!status) return "L2 summary not cached";
  if (status.status === "queued") return "L2 summary queued";
  if (status.status === "running") return "L2 summary running";
  if (status.status === "error") return status.error || "L2 summary failed";
  if (status.status === "unavailable") return status.error || "L2 summary unavailable";
  return "L2 summary not cached";
}

function l2Badge(atom: AtomEntry, status?: SummaryStatusEntry): string | null {
  if (atom.available_levels.includes("L2_SUMMARY")) return "L2 ready";
  if (status?.status === "queued" || status?.status === "running") return `L2 ${status.status}`;
  if (status?.status === "error") return "L2 error";
  if (status?.status === "unavailable") return "L2 off";
  return null;
}

function levelReasons(atom: AtomEntry, status?: SummaryStatusEntry) {
  const reason = l2Reason(atom, status);
  return reason ? { L2_SUMMARY: reason } : undefined;
}

function editableLevelsForAtoms(atoms: AtomEntry[], pinnedAtoms: Set<string>): string[] {
  const editable = atoms.filter((atom) => !atom.protected && !pinnedAtoms.has(atom.atom_id));
  if (editable.length === 0) return [];
  return editable
    .map((atom) => atom.available_levels)
    .reduce((acc, levels) => acc.filter((level) => levels.includes(level)));
}

function levelReasonsForAtoms(
  atoms: AtomEntry[],
  statuses: Record<string, SummaryStatusEntry>,
) {
  if (atoms.every((atom) => atom.available_levels.includes("L2_SUMMARY"))) {
    return undefined;
  }
  const reason =
    atoms
      .map((atom) => l2Reason(atom, statuses[atom.atom_id]))
      .find((item): item is string => Boolean(item)) || "L2 summary not ready for every atom";
  return { L2_SUMMARY: reason };
}

export function useNavigateBack() {
  return (_path: string) => {
    window.location.href = "/_ui/";
  };
}

function useLiveRemaining(
  heldAt: number | null,
  timeoutSeconds: number | null,
  stopped: boolean,
): number {
  const [remaining, setRemaining] = useState(0);

  useEffect(() => {
    if (stopped || heldAt === null || timeoutSeconds === null) {
      return;
    }

    function compute(): number {
      const elapsed = (Date.now() / 1000) - heldAt!;
      return Math.max(0, timeoutSeconds! - elapsed);
    }

    setRemaining(compute());
    const timer = setInterval(() => {
      const r = compute();
      setRemaining(r);
    }, 1000);
    return () => clearInterval(timer);
  }, [heldAt, timeoutSeconds, stopped]);

  return remaining;
}

function PendingBanner() {
  const detail = usePendingStore((s) => s.detail);
  const released = usePendingStore((s) => s.released);
  const remaining = useLiveRemaining(
    detail?.held_at ?? null,
    detail?.timeout_seconds ?? null,
    !detail || released,
  );

  if (!detail) return null;

  return (
    <div className="flex items-baseline gap-2 border-b border-border px-1 py-1.5 text-xs">
      <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
        Pending Review
      </span>
      <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
        {detail.format}
      </span>
      <span className="font-mono-display text-[10px] text-text-quaternary">
        {detail.model}
      </span>
      <span className="flex-1" />
      <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {Math.round(remaining)}s remaining
      </span>
    </div>
  );
}

function SegmentStatusBanner() {
  const detail = usePendingStore((s) => s.detail);
  if (!detail || detail.view_mode === "segment") return null;

  const reason =
    detail.segment_status.reason === "stale_segment"
      ? "stale"
      : detail.segment_status.reason === "store_error"
        ? "store error"
        : "not ready";

  return (
    <div className="border-b border-border px-1 py-1.5 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
      Compact fallback - segments {reason}
    </div>
  );
}

type PendingViewMode = "segments" | "original" | "compare";

function ViewTabs({
  mode,
  onChange,
}: {
  mode: PendingViewMode;
  onChange: (mode: PendingViewMode) => void;
}) {
  const tabs: PendingViewMode[] = ["segments", "original", "compare"];
  return (
    <div
      role="tablist"
      aria-label="Pending request views"
      className="flex gap-px border-b border-border py-1"
    >
      {tabs.map((tab) => (
        <button
          key={tab}
          type="button"
          role="tab"
          aria-selected={mode === tab}
          onClick={() => onChange(tab)}
          className={`font-mono-display px-2 py-1 text-[10px] uppercase ${
            mode === tab
              ? "bg-surface-hover text-text-primary"
              : "text-text-quaternary hover:text-text-tertiary"
          }`}
        >
          {tab}
        </button>
      ))}
    </div>
  );
}

function OriginalRequestPanel() {
  const detail = usePendingStore((s) => s.detail);
  if (!detail) return null;
  return (
    <pre className="max-h-[55vh] overflow-auto whitespace-pre-wrap break-words border-b border-border px-1 py-2 font-mono text-[10px] leading-relaxed text-text-tertiary">
      {JSON.stringify(detail.raw_request, null, 2)}
    </pre>
  );
}

type ComparePreviewData =
  | PendingPreviewResponse
  | NonNullable<PendingDetailResponse["preview"]>;

function compareOriginalTokens(preview: ComparePreviewData): number {
  return "original_tokens" in preview
    ? preview.original_tokens
    : preview.total_original_tokens;
}

function compareRewrittenTokens(preview: ComparePreviewData): number {
  return "rewritten_tokens" in preview
    ? preview.rewritten_tokens
    : preview.total_rewritten_tokens;
}

function compareContentDiffs(preview: ComparePreviewData): ContentDiffEntry[] {
  return "content_diffs" in preview ? preview.content_diffs : [];
}

function ComparePanel({
  preview,
  loading,
  error,
}: {
  preview: ComparePreviewData | null;
  loading: boolean;
  error: string | null;
}) {
  const detail = usePendingStore((s) => s.detail);
  if (!detail) return null;

  if (loading && !preview) {
    return (
      <div className="border-b border-border px-1 py-2 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
        Building compare preview...
      </div>
    );
  }

  if (error && !preview) {
    return (
      <div className="border-b border-border px-1 py-2 font-mono-display text-[10px] uppercase tracking-wide text-red-400">
        Compare unavailable: {error}
      </div>
    );
  }

  if (!preview) {
    return (
      <div className="border-b border-border px-1 py-2 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
        No compare preview available
      </div>
    );
  }

  const atomMap = new Map(detail.atoms.map((atom) => [atom.atom_id, atom]));
  const rows: ProposalDiffEntry[] = preview.per_atom_diff ?? [];
  const originalTokens = compareOriginalTokens(preview);
  const rewrittenTokens = compareRewrittenTokens(preview);
  const contentByAtom = new Map(
    compareContentDiffs(preview).map((entry) => [entry.atom_id, entry]),
  );

  return (
    <div className="border-b border-border">
      <div className="flex items-baseline gap-3 px-1 py-1.5 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
        <span>
          {originalTokens.toLocaleString()}-&gt;{rewrittenTokens.toLocaleString()}t
        </span>
        <span>saved {preview.estimated_tokens_saved.toLocaleString()}t</span>
        {loading && <span>updating...</span>}
        {error && <span className="text-red-400">last update failed</span>}
      </div>
      {rows.length === 0 && (
        <div className="px-1 py-2 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
          No atom-level diff available
        </div>
      )}
      {rows.map((row) => {
        const atom = atomMap.get(row.atom_id);
        const content = contentByAtom.get(row.atom_id);
        return (
          <div
            key={row.atom_id}
            className="border-t border-border px-1 py-1.5 text-xs"
          >
            <div className="flex items-baseline gap-2">
              <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
                {atom ? String(atom.position + 1).padStart(2, "0") : "--"}
              </span>
              <span className="min-w-0 flex-1 truncate text-text-secondary">
                {atom?.summary_l1 || row.atom_id}
              </span>
              <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
                {row.level}
              </span>
              <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
                {row.original_tokens.toLocaleString()}-&gt;{row.rewritten_tokens.toLocaleString()}t
              </span>
              {row.changed && (
                <span className="font-mono-display text-[10px] uppercase text-cache-hit">
                  changed
                </span>
              )}
            </div>
            {row.changed && content && (
              <div className="mt-1 grid gap-1 md:grid-cols-2">
                <div className="min-w-0 bg-surface px-2 py-1">
                  <div className="mb-1 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
                    Original{content.original_truncated ? " clipped" : ""}
                  </div>
                  <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-[10px] leading-relaxed text-text-tertiary">
                    {content.original_text || "(empty)"}
                  </pre>
                </div>
                <div className="min-w-0 bg-surface-hover px-2 py-1">
                  <div className="mb-1 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary">
                    Rewritten{content.rewritten_truncated ? " clipped" : ""}
                  </div>
                  <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-[10px] leading-relaxed text-text-secondary">
                    {content.rewritten_text || "(empty)"}
                  </pre>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function cacheConfidenceLabel(risks: CacheRiskEntry[]): string {
  const order = ["unknown", "low", "medium", "high"];
  return risks
    .map((risk) => risk.confidence)
    .sort((a, b) => order.indexOf(a) - order.indexOf(b))[0] || "unknown";
}

function CacheWarningBanner({
  acknowledged,
  onAcknowledge,
}: {
  acknowledged: boolean;
  onAcknowledge: () => void;
}) {
  const detail = usePendingStore((s) => s.detail);
  const editedLevels = usePendingStore((s) => s.editedLevels);
  if (!detail || !editedLevels || acknowledged) return null;

  const selected = Object.entries(editedLevels)
    .filter(([, level]) => level !== "L3_FULL")
    .map(([atomId]) => detail.cache_risks[atomId])
    .filter((risk): risk is CacheRiskEntry => Boolean(risk));
  const breaking = selected.filter((risk) => risk.risk === "breaking");
  const unknown = selected.filter((risk) => risk.risk === "unknown");

  if (breaking.length > 0) {
    const tokens = breaking.reduce((sum, risk) => sum + risk.invalidated_cached_tokens, 0);
    const knownCosts = breaking
      .map((risk) => risk.estimated_extra_cost_usd)
      .filter((cost): cost is number => typeof cost === "number");
    const cost = knownCosts.length > 0 ? knownCosts.reduce((sum, item) => sum + item, 0) : null;
    const confidence = cacheConfidenceLabel(breaking);
    const bestEffort = detail.cache_frontier.provider !== "anthropic" || confidence !== "high";
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center gap-2 border-b border-cache-create px-1 py-1.5 text-xs"
      >
        <span className="font-mono-display text-[10px] uppercase tracking-wide text-cache-create">
          Cache breaking
        </span>
        <span className="font-mono-display text-[10px] tabular-nums text-text-tertiary">
          {tokens.toLocaleString()} cached tok
          {cost !== null && ` - ~$${cost.toFixed(2)} extra`}
        </span>
        <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
          {bestEffort ? "best-effort" : "confidence"} {confidence}
        </span>
        <span className="flex-1" />
        <button
          type="button"
          onClick={onAcknowledge}
          className="font-mono-display text-[10px] uppercase text-text-tertiary hover:text-text-primary"
        >
          Acknowledge
        </button>
      </div>
    );
  }

  if (unknown.length > 0) {
    const confidence = cacheConfidenceLabel(unknown);
    return (
      <div
        role="alert"
        className="border-b border-border px-1 py-1.5 font-mono-display text-[10px] uppercase tracking-wide text-text-quaternary"
      >
        Cache impact unknown - confidence {confidence}
      </div>
    );
  }

  return null;
}

function PendingAtomRow({
  atom,
  status,
  pinned,
  selected,
  onSelect,
}: {
  atom: AtomEntry;
  status?: SummaryStatusEntry;
  pinned: boolean;
  selected: boolean;
  onSelect: () => void;
}) {
  const editedLevels = usePendingStore((s) => s.editedLevels);
  const setAtomLevel = usePendingStore((s) => s.setAtomLevel);
  const togglePin = usePendingStore((s) => s.togglePin);
  const level = editedLevels?.[atom.atom_id] ?? "L3_FULL";
  const badge = l2Badge(atom, status);

  return (
    <div
      role="option"
      aria-selected={selected}
      tabIndex={0}
      onClick={onSelect}
      onFocus={onSelect}
      className={`flex items-baseline gap-1.5 py-0.5 pl-5 text-xs outline-none ${
        selected ? "bg-surface-hover" : "focus:bg-surface"
      }`}
    >
      <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {String(atom.position + 1).padStart(2, "0")}
      </span>
      <span className="min-w-0 flex-1 truncate text-text-tertiary">
        {atom.summary_l1 || "(empty)"}
      </span>
      {badge && (
        <span className="shrink-0 font-mono-display text-[10px] uppercase text-text-quaternary">
          {badge}
        </span>
      )}
      {atom.protected ? (
        <span className="font-mono-display text-[10px] uppercase text-composition-current">
          prot
        </span>
      ) : (
        <button
          type="button"
          aria-label={`${pinned ? "Unpin" : "Pin"} atom ${atom.position + 1}`}
          aria-pressed={pinned}
          onClick={(event) => {
            event.stopPropagation();
            togglePin(atom.atom_id);
            onSelect();
          }}
          className={`font-mono-display text-[10px] uppercase ${
            pinned
              ? "text-composition-current"
              : "text-text-quaternary hover:text-text-tertiary"
          }`}
        >
          pin
        </button>
      )}
      {atom.protected ? null : pinned ? (
        <LevelControl
          currentLevel="L3_FULL"
          disabled
          availableLevels={atom.available_levels}
          levelReasons={levelReasons(atom, status)}
          onChange={() => undefined}
        />
      ) : (
        <LevelControl
          currentLevel={level}
          disabled={false}
          availableLevels={atom.available_levels}
          levelReasons={levelReasons(atom, status)}
          onChange={(lev) => setAtomLevel(atom.atom_id, lev)}
        />
      )}
      <span className="shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {atom.tokens.toLocaleString()}t
      </span>
    </div>
  );
}

function PendingSegmentRow({
  segment,
  selectedAtomId,
  onSelectAtom,
}: {
  segment: SegmentEntry;
  selectedAtomId: string | null;
  onSelectAtom: (atomId: string) => void;
}) {
  const expandedGroups = usePendingStore((s) => s.expandedGroups);
  const toggleGroup = usePendingStore((s) => s.toggleGroup);
  const editedLevels = usePendingStore((s) => s.editedLevels);
  const setGroupLevel = usePendingStore((s) => s.setGroupLevel);
  const setAtomLevel = usePendingStore((s) => s.setAtomLevel);
  const pinnedAtoms = usePendingStore((s) => s.pinnedAtoms);
  const detail = usePendingStore((s) => s.detail);

  const expanded = expandedGroups.has(segment.segment_id);
  const count = segment.atom_ids.length;
  const isMulti = count > 1;
  const firstAid = segment.atom_ids[0];

  const atomMap = detail
    ? new Map(detail.atoms.map((a) => [a.atom_id, a]))
    : new Map();
  const segmentAtoms = segment.atom_ids
    .map((aid) => atomMap.get(aid))
    .filter((atom): atom is AtomEntry => Boolean(atom));
  const availableLevels = editableLevelsForAtoms(segmentAtoms, pinnedAtoms);
  const reasons = detail ? levelReasonsForAtoms(segmentAtoms, detail.summary_statuses) : undefined;
  const groupL2Badge =
    detail &&
    segmentAtoms
      .map((atom) => l2Badge(atom, detail.summary_statuses[atom.atom_id]))
      .find((item): item is string => Boolean(item));

  return (
    <div className="border-b border-border">
      <div
        role="option"
        aria-selected={Boolean(firstAid && firstAid === selectedAtomId)}
        tabIndex={0}
        onClick={() => firstAid && onSelectAtom(firstAid)}
        onFocus={() => firstAid && onSelectAtom(firstAid)}
        className={`flex w-full items-baseline gap-1.5 px-1 py-1 text-xs ${
          firstAid && firstAid === selectedAtomId
            ? "bg-surface-hover"
            : isMulti
              ? "hover:bg-surface focus:bg-surface"
              : "focus:bg-surface"
        }`}
      >
        {isMulti ? (
          <button
            type="button"
            onClick={() => toggleGroup(segment.segment_id)}
            aria-expanded={expanded}
            aria-label={`${expanded ? "Collapse" : "Expand"} segment ${segment.label}`}
            className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary text-left"
          >
            {String(segment.position + 1).padStart(2, "0")}
          </button>
        ) : (
          <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
            {String(segment.position + 1).padStart(2, "0")}
          </span>
        )}
        <span className="min-w-0 flex-1 truncate text-text-secondary">
          {segment.label || segment.summary_l1 || "(empty)"}
        </span>
        <span className="flex shrink-0 items-center gap-1 text-[10px]">
          {groupL2Badge && (
            <span className="font-mono-display uppercase text-text-quaternary">
              {groupL2Badge}
            </span>
          )}
          {segment.protected ? (
            <span className="font-mono-display uppercase text-composition-current">
              prot
            </span>
          ) : editedLevels && firstAid ? (
            availableLevels.length > 0 ? (
              <LevelControl
                currentLevel={editedLevels[firstAid] ?? "L3_FULL"}
                disabled={false}
                availableLevels={availableLevels}
                levelReasons={reasons}
                onChange={(lev) =>
                  isMulti
                    ? setGroupLevel([...segment.atom_ids], lev)
                    : setAtomLevel(firstAid, lev)
                }
              />
            ) : (
              <span className="font-mono-display uppercase text-composition-current">
                pinned
              </span>
            )
          ) : null}
          {isMulti && (
            <span className="font-mono-display tabular-nums text-text-quaternary">
              x{count}
            </span>
          )}
          <span className="font-mono-display tabular-nums text-text-quaternary">
            {segment.tokens.toLocaleString()}t
          </span>
        </span>
      </div>
      {expanded &&
        segment.atom_ids.map((aid) => {
          const atom = atomMap.get(aid);
          if (!atom) return null;
          return (
            <PendingAtomRow
              key={aid}
              atom={atom}
              status={detail?.summary_statuses[aid]}
              pinned={pinnedAtoms.has(aid)}
              selected={selectedAtomId === aid}
              onSelect={() => onSelectAtom(aid)}
            />
          );
        })}
    </div>
  );
}

function EditorToolbar() {
  const undo = usePendingStore((s) => s.undo);
  const redo = usePendingStore((s) => s.redo);
  const resetToProposed = usePendingStore((s) => s.resetToProposed);
  const canUndo = usePendingStore((s) => s.undoStack.length > 0);
  const canRedo = usePendingStore((s) => s.redoStack.length > 0);

  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-border py-1">
      <button
        type="button"
        disabled={!canUndo}
        onClick={undo}
        className="font-mono-display px-2 py-1 text-[10px] uppercase text-text-tertiary hover:bg-surface hover:text-text-secondary disabled:cursor-not-allowed disabled:opacity-35"
      >
        Undo
      </button>
      <button
        type="button"
        disabled={!canRedo}
        onClick={redo}
        className="font-mono-display px-2 py-1 text-[10px] uppercase text-text-tertiary hover:bg-surface hover:text-text-secondary disabled:cursor-not-allowed disabled:opacity-35"
      >
        Redo
      </button>
      <button
        type="button"
        onClick={resetToProposed}
        className="font-mono-display px-2 py-1 text-[10px] uppercase text-text-tertiary hover:bg-surface hover:text-text-secondary"
      >
        Reset proposed
      </button>
    </div>
  );
}

export default function PendingEditor({ requestId }: { requestId: string }) {
  const detail = usePendingStore((s) => s.detail);
  const loading = usePendingStore((s) => s.loading);
  const error = usePendingStore((s) => s.error);
  const released = usePendingStore((s) => s.released);
  const releasing = usePendingStore((s) => s.releasing);
  const editedLevels = usePendingStore((s) => s.editedLevels);
  const pinnedAtoms = usePendingStore((s) => s.pinnedAtoms);
  const loadDetail = usePendingStore((s) => s.loadDetail);
  const release = usePendingStore((s) => s.release);
  const useAuto = usePendingStore((s) => s.useAuto);
  const setAtomLevel = usePendingStore((s) => s.setAtomLevel);
  const togglePin = usePendingStore((s) => s.togglePin);
  const undo = usePendingStore((s) => s.undo);
  const redo = usePendingStore((s) => s.redo);
  const restoreDraft = usePendingStore((s) => s.restoreDraft);
  const reset = usePendingStore((s) => s.reset);
  const navigate = useNavigateBack();
  const [viewMode, setViewMode] = useState<PendingViewMode>("segments");
  const [cacheWarningAcknowledged, setCacheWarningAcknowledged] = useState(false);
  const [selectedAtomId, setSelectedAtomId] = useState<string | null>(null);
  const [draftLoadedFor, setDraftLoadedFor] = useState<string | null>(null);
  const [comparePreview, setComparePreview] =
    useState<PendingPreviewResponse | null>(null);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);
  const editedKey = JSON.stringify(editedLevels ?? {});
  const pinnedKey = JSON.stringify([...pinnedAtoms].sort());
  const orderedAtomIds = useMemo(
    () => detail?.atoms.map((atom) => atom.atom_id) ?? [],
    [detail],
  );
  const atomMap = useMemo(
    () => new Map(detail?.atoms.map((atom) => [atom.atom_id, atom]) ?? []),
    [detail],
  );

  useEffect(() => {
    reset();
    setViewMode("segments");
    setCacheWarningAcknowledged(false);
    setSelectedAtomId(null);
    setDraftLoadedFor(null);
    setComparePreview(null);
    setCompareLoading(false);
    setCompareError(null);
    loadDetail(requestId);
    return () => reset();
  }, [requestId, loadDetail, reset]);

  useEffect(() => {
    setCacheWarningAcknowledged(false);
  }, [editedKey]);

  useEffect(() => {
    if (!detail || draftLoadedFor === requestId) return;
    const draft = readDraft(requestId);
    if (draft) restoreDraft(draft.levels, draft.pinnedAtoms);
    setDraftLoadedFor(requestId);
  }, [detail, draftLoadedFor, requestId, restoreDraft]);

  useEffect(() => {
    if (!detail || selectedAtomId || orderedAtomIds.length === 0) return;
    setSelectedAtomId(orderedAtomIds[0] ?? null);
  }, [detail, orderedAtomIds, selectedAtomId]);

  useEffect(() => {
    if (!detail || !editedLevels || released) return;
    writeDraft(requestId, editedLevels, pinnedAtoms);
    const timer = window.setInterval(() => {
      writeDraft(requestId, editedLevels, pinnedAtoms);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [detail, editedKey, pinnedKey, editedLevels, pinnedAtoms, released, requestId]);

  useEffect(() => {
    if (released) clearDraft(requestId);
  }, [released, requestId]);

  useEffect(() => {
    if (viewMode !== "compare" || !detail || !editedLevels) return;
    let cancelled = false;
    setCompareLoading(true);
    setCompareError(null);
    previewPending(requestId, editedLevels, [...pinnedAtoms])
      .then((data) => {
        if (cancelled) return;
        setComparePreview(data);
      })
      .catch((e) => {
        if (cancelled) return;
        setComparePreview(null);
        setCompareError(e.message);
      })
      .finally(() => {
        if (!cancelled) setCompareLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [detail, editedKey, editedLevels, pinnedAtoms, requestId, viewMode]);

  useEffect(() => {
    function selectRelative(delta: number) {
      if (orderedAtomIds.length === 0) return;
      const current = selectedAtomId
        ? Math.max(0, orderedAtomIds.indexOf(selectedAtomId))
        : 0;
      const next = Math.min(Math.max(current + delta, 0), orderedAtomIds.length - 1);
      setSelectedAtomId(orderedAtomIds[next] ?? null);
    }

    function onKeyDown(event: KeyboardEvent) {
      if (!detail || released || releasing) return;
      if (event.defaultPrevented || ignoreShortcutTarget(event.target, event.key)) return;

      const key = event.key.toLowerCase();
      if ((event.metaKey || event.ctrlKey) && key === "z") {
        event.preventDefault();
        if (event.shiftKey) redo();
        else undo();
        return;
      }
      if ((event.metaKey || event.ctrlKey) && key === "y") {
        event.preventDefault();
        redo();
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        selectRelative(1);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        selectRelative(-1);
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        release(requestId);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        useAuto(requestId);
        return;
      }
      if (key === "p" && selectedAtomId) {
        const atom = atomMap.get(selectedAtomId);
        if (atom && !atom.protected) {
          event.preventDefault();
          togglePin(selectedAtomId);
        }
        return;
      }
      const level = LEVEL_BY_KEY[event.key];
      if (level && selectedAtomId) {
        const atom = atomMap.get(selectedAtomId);
        if (
          atom &&
          !atom.protected &&
          !pinnedAtoms.has(selectedAtomId) &&
          atom.available_levels.includes(level)
        ) {
          event.preventDefault();
          setAtomLevel(selectedAtomId, level);
        }
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    atomMap,
    detail,
    orderedAtomIds,
    pinnedAtoms,
    redo,
    release,
    released,
    releasing,
    requestId,
    selectedAtomId,
    setAtomLevel,
    togglePin,
    undo,
    useAuto,
  ]);

  if (loading) {
    return (
      <div className="flex flex-1 items-center justify-center p-4">
        <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
          Loading pending request...
        </span>
      </div>
    );
  }

  if (error && !detail) {
    return (
      <div className="flex flex-1 items-center justify-center p-4">
        <div className="text-center">
          <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
            Request not found or already released
          </span>
          <div className="mt-3">
            <button
              type="button"
              onClick={() => navigate("/_ui/")}
              className="font-mono-display text-[10px] uppercase text-text-tertiary hover:text-text-secondary"
            >
              Back to dashboard
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (released) {
    return (
      <div className="flex flex-1 items-center justify-center p-4">
        <div className="text-center">
          <span className="font-mono-display text-[10px] uppercase text-text-tertiary">
            Request released
          </span>
          <div className="mt-3">
            <button
              type="button"
              onClick={() => navigate("/_ui/")}
              className="font-mono-display text-[10px] uppercase text-text-tertiary hover:text-text-secondary"
            >
              Back to dashboard
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!detail) return null;

  return (
    <div
      role="region"
      aria-label="Pending HITL editor"
      className="flex min-h-0 flex-1 flex-col"
    >
      <div className="p-4">
        <PendingBanner />
        <SegmentStatusBanner />
        <CacheWarningBanner
          acknowledged={cacheWarningAcknowledged}
          onAcknowledge={() => setCacheWarningAcknowledged(true)}
        />
        <ViewTabs mode={viewMode} onChange={setViewMode} />
        <EditorToolbar />
        {viewMode === "segments" && (
          <div role="listbox" aria-label="Pending request atoms">
            {detail.segments.map((segment) => (
              <PendingSegmentRow
                key={segment.segment_id}
                segment={segment}
                selectedAtomId={selectedAtomId}
                onSelectAtom={setSelectedAtomId}
              />
            ))}
          </div>
        )}
        {viewMode === "original" && <OriginalRequestPanel />}
        {viewMode === "compare" && (
          <ComparePanel
            preview={comparePreview ?? detail.preview}
            loading={compareLoading}
            error={compareError}
          />
        )}
        <div className="mt-4 flex gap-3 border-t border-border pt-3">
          <button
            type="button"
            disabled={releasing}
            aria-label="Release pending request with current recipe"
            onClick={() => release(requestId)}
            className="font-mono-display text-[10px] uppercase tracking-wider bg-surface-hover px-3 py-1.5 text-text-primary hover:bg-surface disabled:opacity-50"
          >
            Release with this recipe
          </button>
          <button
            type="button"
            disabled={releasing}
            aria-label="Release pending request with auto proposal"
            onClick={() => useAuto(requestId)}
            className="font-mono-display text-[10px] uppercase tracking-wider px-3 py-1.5 text-text-tertiary hover:text-text-secondary hover:bg-surface disabled:opacity-50"
          >
            Use auto proposal
          </button>
        </div>
        {error && (
          <div className="mt-2 font-mono-display text-[10px] text-red-400">
            {error}
          </div>
        )}
      </div>
    </div>
  );
}
