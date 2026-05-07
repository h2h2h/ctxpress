import { useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { AtomEntry, LevelName } from "../api/types";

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

const LEVEL_OPTIONS: LevelName[] = ["L0_METADATA", "L1_PREVIEW", "L3_FULL", "L4_STUB"];
const LEVEL_SHORT: Record<string, string> = {
  L0_METADATA: "L0",
  L1_PREVIEW: "L1",
  L3_FULL: "L3",
  L4_STUB: "L4",
};

function LevelControl({
  currentLevel,
  disabled,
  onChange,
}: {
  currentLevel: LevelName;
  disabled: boolean;
  onChange: (level: LevelName) => void;
}) {
  if (disabled) {
    return (
      <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
        L3
      </span>
    );
  }
  return (
    <span className="inline-flex gap-px">
      {LEVEL_OPTIONS.map((lev) => (
        <button
          key={lev}
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onChange(lev);
          }}
          className={`font-mono-display px-1 text-[10px] leading-tight ${
            currentLevel === lev
              ? "bg-surface-hover text-text-primary"
              : "text-text-quaternary hover:text-text-tertiary"
          }`}
        >
          {LEVEL_SHORT[lev]}
        </button>
      ))}
    </span>
  );
}

function ProposalBanner() {
  const proposal = useSessionsStore((s) => s.proposal);
  const previewResult = useSessionsStore((s) => s.previewResult);
  const editedLevels = useSessionsStore((s) => s.editedLevels);

  if (!proposal) return null;

  const isEdited = editedLevels !== null;
  const hasChanges =
    isEdited &&
    Object.keys(editedLevels).some(
      (k) => editedLevels[k] !== proposal.recipe.block_levels[k],
    );

  const displayTokens = previewResult
    ? previewResult.rewritten_tokens
    : proposal.recipe.metadata.estimated_tokens_in;
  const displaySaved = previewResult
    ? previewResult.estimated_tokens_saved
    : proposal.recipe.metadata.estimated_tokens_saved;

  return (
    <div className="flex items-baseline gap-2 border-b border-border px-1 py-1.5 text-xs">
      <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
        Proposal
      </span>
      <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {proposal.policy.usage_ratio >= 1 ? "100" : (proposal.policy.usage_ratio * 100).toFixed(0)}% used
      </span>
      {proposal.policy.triggered && (
        <span className="font-mono-display text-[10px] text-cache-fresh">
          triggered
        </span>
      )}
      <span className="flex-1" />
      <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {displayTokens.toLocaleString()} tok
        {displaySaved > 0 && (
          <span className="ml-1 text-cache-hit">-{displaySaved.toLocaleString()}</span>
        )}
      </span>
      {hasChanges && (
        <span className="font-mono-display text-[10px] text-composition-current">
          edited
        </span>
      )}
    </div>
  );
}

function GroupAtomRow({
  atom,
  level,
  onLevelChange,
}: {
  atom: AtomEntry;
  level: LevelName | undefined;
  onLevelChange: (atomId: string, level: LevelName) => void;
}) {
  const label = KIND_LABELS[atom.kind] ?? atom.kind;
  return (
    <div className="flex items-baseline gap-1.5 py-0.5 pl-5 text-xs">
      <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {String(atom.position + 1).padStart(2, "0")}
      </span>
      <span className="w-10 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
        {label}
      </span>
      <span className="min-w-0 flex-1 truncate text-text-tertiary">
        {atom.summary_l1 || "(empty)"}
      </span>
      <LevelControl
        currentLevel={level ?? "L3_FULL"}
        disabled={atom.protected}
        onChange={(lev) => onLevelChange(atom.atom_id, lev)}
      />
      <span className="shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {atom.tokens.toLocaleString()}t
      </span>
    </div>
  );
}

export default function WorkspaceSection() {
  const workspace = useSessionsStore((s) => s.workspace);
  const editedLevels = useSessionsStore((s) => s.editedLevels);
  const setAtomLevel = useSessionsStore((s) => s.setAtomLevel);
  const setGroupLevel = useSessionsStore((s) => s.setGroupLevel);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());

  if (!workspace || workspace.compact_groups.length === 0) return null;

  const atomMap = new Map(workspace.atoms.map((a) => [a.atom_id, a]));

  function toggle(gid: string) {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(gid)) next.delete(gid);
      else next.add(gid);
      return next;
    });
  }

  return (
    <section>
      <div className="border-b border-border py-2">
        <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
          Workspace
        </span>
        <span className="ml-2 font-mono-display text-[10px] tabular-nums text-text-quaternary">
          {workspace.totals.group_count} groups · {workspace.totals.total_tokens.toLocaleString()} tok
        </span>
      </div>
      <ProposalBanner />
      <div>
        {workspace.compact_groups.map((g) => {
          const expanded = expandedIds.has(g.group_id);
          const label = KIND_LABELS[g.kind] ?? g.kind;
          const count = g.atom_ids.length;
          const isMulti = count > 1;
          const firstAid = g.atom_ids[0];
          return (
            <div key={g.group_id} className="border-b border-border">
              <div
                className={`flex w-full items-baseline gap-1.5 px-1 py-1 text-xs ${
                  isMulti ? "hover:bg-surface" : ""
                }`}
              >
                {isMulti ? (
                  <button
                    type="button"
                    onClick={() => toggle(g.group_id)}
                    className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary text-left"
                  >
                    {String(g.position + 1).padStart(2, "0")}
                  </button>
                ) : (
                  <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
                    {String(g.position + 1).padStart(2, "0")}
                  </span>
                )}
                <span className="w-10 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
                  {label}
                </span>
                <span className="min-w-0 flex-1 truncate text-text-secondary">
                  {g.summary_l1 || "(empty)"}
                </span>
                <span className="flex shrink-0 items-center gap-1 text-[10px]">
                  {g.protected ? (
                    <span className="font-mono-display uppercase text-composition-current">
                      prot
                    </span>
                  ) : editedLevels && firstAid ? (
                    <LevelControl
                      currentLevel={editedLevels[firstAid] ?? "L3_FULL"}
                      disabled={false}
                      onChange={(lev) =>
                        isMulti
                          ? setGroupLevel([...g.atom_ids], lev)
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
                    {g.tokens.toLocaleString()}t
                  </span>
                </span>
              </div>
              {expanded &&
                g.atom_ids.map((aid) => {
                  const atom = atomMap.get(aid);
                  if (!atom) return null;
                  return (
                    <GroupAtomRow
                      key={aid}
                      atom={atom}
                      level={editedLevels?.[aid]}
                      onLevelChange={setAtomLevel}
                    />
                  );
                })}
            </div>
          );
        })}
      </div>
    </section>
  );
}
