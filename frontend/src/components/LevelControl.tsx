import type { LevelName } from "../api/types";

const LEVEL_OPTIONS: LevelName[] = [
  "L0_METADATA",
  "L1_PREVIEW",
  "L2_SUMMARY",
  "L3_FULL",
  "L4_STUB",
];
const LEVEL_SHORT: Record<string, string> = {
  L0_METADATA: "L0",
  L1_PREVIEW: "L1",
  L2_SUMMARY: "L2",
  L3_FULL: "L3",
  L4_STUB: "L4",
};

export { LEVEL_OPTIONS, LEVEL_SHORT };

export default function LevelControl({
  currentLevel,
  disabled,
  availableLevels,
  levelReasons,
  onChange,
}: {
  currentLevel: LevelName;
  disabled: boolean;
  availableLevels?: string[];
  levelReasons?: Partial<Record<LevelName, string>>;
  onChange: (level: LevelName) => void;
}) {
  if (disabled) {
    return (
      <span className="font-mono-display text-[10px] uppercase text-text-quaternary">
        {LEVEL_SHORT[currentLevel] ?? "L3"}
      </span>
    );
  }
  const available = new Set(availableLevels ?? LEVEL_OPTIONS);
  return (
    <span className="inline-flex gap-px">
      {LEVEL_OPTIONS.map((lev) => {
        const optionDisabled = !available.has(lev);
        return (
          <button
            key={lev}
            type="button"
            disabled={optionDisabled}
            title={levelReasons?.[lev]}
            aria-label={`Set level ${LEVEL_SHORT[lev]}`}
            aria-pressed={currentLevel === lev}
            onClick={(e) => {
              e.stopPropagation();
              if (!optionDisabled) onChange(lev);
            }}
            className={`font-mono-display px-1 text-[10px] leading-tight ${
              currentLevel === lev
                ? "bg-surface-hover text-text-primary"
                : optionDisabled
                  ? "cursor-not-allowed text-text-quaternary opacity-35"
                  : "text-text-quaternary hover:text-text-tertiary"
            }`}
          >
            {LEVEL_SHORT[lev]}
          </button>
        );
      })}
    </span>
  );
}
