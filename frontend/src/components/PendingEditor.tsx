import { useEffect, useState } from "react";
import { usePendingStore } from "../store/pending";
import LevelControl from "./LevelControl";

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

function PendingAtomRow({
  atomId,
  summary,
  position,
  tokens,
  protected: isProtected,
}: {
  atomId: string;
  summary: string;
  position: number;
  tokens: number;
  protected: boolean;
}) {
  const editedLevels = usePendingStore((s) => s.editedLevels);
  const setAtomLevel = usePendingStore((s) => s.setAtomLevel);
  const level = editedLevels?.[atomId] ?? "L3_FULL";

  return (
    <div className="flex items-baseline gap-1.5 py-0.5 pl-5 text-xs">
      <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {String(position + 1).padStart(2, "0")}
      </span>
      <span className="min-w-0 flex-1 truncate text-text-tertiary">
        {summary || "(empty)"}
      </span>
      {isProtected ? (
        <span className="font-mono-display text-[10px] uppercase text-composition-current">
          prot
        </span>
      ) : (
        <LevelControl
          currentLevel={level}
          disabled={false}
          onChange={(lev) => setAtomLevel(atomId, lev)}
        />
      )}
      <span className="shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {tokens.toLocaleString()}t
      </span>
    </div>
  );
}

function PendingCompactGroupRow({
  group,
}: {
  group: {
    group_id: string;
    kind: string;
    position: number;
    atom_ids: string[];
    tokens: number;
    summary_l1: string;
    protected: boolean;
  };
}) {
  const expandedGroups = usePendingStore((s) => s.expandedGroups);
  const toggleGroup = usePendingStore((s) => s.toggleGroup);
  const editedLevels = usePendingStore((s) => s.editedLevels);
  const setGroupLevel = usePendingStore((s) => s.setGroupLevel);
  const setAtomLevel = usePendingStore((s) => s.setAtomLevel);
  const detail = usePendingStore((s) => s.detail);

  const expanded = expandedGroups.has(group.group_id);
  const label = KIND_LABELS[group.kind] ?? group.kind;
  const count = group.atom_ids.length;
  const isMulti = count > 1;
  const firstAid = group.atom_ids[0];

  const atomMap = detail
    ? new Map(detail.atoms.map((a) => [a.atom_id, a]))
    : new Map();

  return (
    <div className="border-b border-border">
      <div
        className={`flex w-full items-baseline gap-1.5 px-1 py-1 text-xs ${
          isMulti ? "hover:bg-surface" : ""
        }`}
      >
        {isMulti ? (
          <button
            type="button"
            onClick={() => toggleGroup(group.group_id)}
            className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary text-left"
          >
            {String(group.position + 1).padStart(2, "0")}
          </button>
        ) : (
          <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
            {String(group.position + 1).padStart(2, "0")}
          </span>
        )}
        <span className="w-10 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
          {label}
        </span>
        <span className="min-w-0 flex-1 truncate text-text-secondary">
          {group.summary_l1 || "(empty)"}
        </span>
        <span className="flex shrink-0 items-center gap-1 text-[10px]">
          {group.protected ? (
            <span className="font-mono-display uppercase text-composition-current">
              prot
            </span>
          ) : editedLevels && firstAid ? (
            <LevelControl
              currentLevel={editedLevels[firstAid] ?? "L3_FULL"}
              disabled={false}
              onChange={(lev) =>
                isMulti
                  ? setGroupLevel([...group.atom_ids], lev)
                  : setAtomLevel(firstAid, lev)
              }
            />
          ) : null}
          {isMulti && (
            <span className="font-mono-display tabular-nums text-text-quaternary">
              x{count}
            </span>
          )}
          <span className="font-mono-display tabular-nums text-text-quaternary">
            {group.tokens.toLocaleString()}t
          </span>
        </span>
      </div>
      {expanded &&
        group.atom_ids.map((aid) => {
          const atom = atomMap.get(aid);
          if (!atom) return null;
          return (
            <PendingAtomRow
              key={aid}
              atomId={aid}
              summary={atom.summary_l1}
              position={atom.position}
              tokens={atom.tokens}
              protected={atom.protected}
            />
          );
        })}
    </div>
  );
}

export default function PendingEditor({ requestId }: { requestId: string }) {
  const detail = usePendingStore((s) => s.detail);
  const loading = usePendingStore((s) => s.loading);
  const error = usePendingStore((s) => s.error);
  const released = usePendingStore((s) => s.released);
  const releasing = usePendingStore((s) => s.releasing);
  const loadDetail = usePendingStore((s) => s.loadDetail);
  const release = usePendingStore((s) => s.release);
  const useAuto = usePendingStore((s) => s.useAuto);
  const reset = usePendingStore((s) => s.reset);
  const navigate = useNavigateBack();

  useEffect(() => {
    reset();
    loadDetail(requestId);
    return () => reset();
  }, [requestId, loadDetail, reset]);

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
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="p-4">
        <PendingBanner />
        <div>
          {detail.compact_groups.map((g) => (
            <PendingCompactGroupRow key={g.group_id} group={g} />
          ))}
        </div>
        <div className="mt-4 flex gap-3 border-t border-border pt-3">
          <button
            type="button"
            disabled={releasing}
            onClick={() => release(requestId)}
            className="font-mono-display text-[10px] uppercase tracking-wider bg-surface-hover px-3 py-1.5 text-text-primary hover:bg-surface disabled:opacity-50"
          >
            Release with this recipe
          </button>
          <button
            type="button"
            disabled={releasing}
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
