import { useState } from "react";
import { useSessionsStore } from "../store/sessions";
import type { AtomEntry } from "../api/types";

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

function GroupAtomRow({ atom }: { atom: AtomEntry }) {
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
      <span className="shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {atom.tokens.toLocaleString()}t
      </span>
    </div>
  );
}

export default function WorkspaceSection() {
  const workspace = useSessionsStore((s) => s.workspace);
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
      <div>
        {workspace.compact_groups.map((g) => {
          const expanded = expandedIds.has(g.group_id);
          const label = KIND_LABELS[g.kind] ?? g.kind;
          const count = g.atom_ids.length;
          const isMulti = count > 1;
          return (
            <div key={g.group_id} className="border-b border-border">
              <button
                type="button"
                onClick={isMulti ? () => toggle(g.group_id) : undefined}
                className={`flex w-full items-baseline gap-1.5 px-1 py-1 text-left text-xs ${
                  isMulti ? "hover:bg-surface" : ""
                }`}
              >
                <span className="w-5 shrink-0 font-mono-display text-[10px] tabular-nums text-text-quaternary">
                  {String(g.position + 1).padStart(2, "0")}
                </span>
                <span className="w-10 shrink-0 font-mono-display text-[10px] uppercase text-text-tertiary">
                  {label}
                </span>
                <span className="min-w-0 flex-1 truncate text-text-secondary">
                  {g.summary_l1 || "(empty)"}
                </span>
                <span className="flex shrink-0 items-center gap-1 text-[10px]">
                  {g.protected && (
                    <span className="font-mono-display uppercase text-composition-current">prot</span>
                  )}
                  {isMulti && (
                    <span className="font-mono-display tabular-nums text-text-quaternary">
                      x{count}
                    </span>
                  )}
                  <span className="font-mono-display tabular-nums text-text-quaternary">
                    {g.tokens.toLocaleString()}t
                  </span>
                </span>
              </button>
              {expanded &&
                g.atom_ids.map((aid) => {
                  const atom = atomMap.get(aid);
                  if (!atom) return null;
                  return <GroupAtomRow key={aid} atom={atom} />;
                })}
            </div>
          );
        })}
      </div>
    </section>
  );
}
