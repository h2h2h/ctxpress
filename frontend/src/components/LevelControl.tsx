import type { LevelName } from "../api/types";

const LEVEL_OPTIONS: LevelName[] = ["L0_METADATA", "L1_PREVIEW", "L3_FULL", "L4_STUB"];
const LEVEL_SHORT: Record<string, string> = {
  L0_METADATA: "L0",
  L1_PREVIEW: "L1",
  L3_FULL: "L3",
  L4_STUB: "L4",
};

export { LEVEL_OPTIONS, LEVEL_SHORT };

export default function LevelControl({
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
