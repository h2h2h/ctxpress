import { useSessionsStore } from "../store/sessions";
import PanelHeader from "./PanelHeader";

interface Segment {
  key: string;
  label: string;
  tokens: number;
  color: string;
}

export default function CompositionStrip({
  onSegmentClick,
}: {
  onSegmentClick?: (key: string) => void;
}) {
  const detail = useSessionsStore((s) => s.turnDetail);

  const a = detail?.analysis;
  const total = a?.total_tokens ?? 0;

  const segments: Segment[] = [
    { key: "system", label: "System", tokens: a?.system_tokens ?? 0, color: "bg-composition-system" },
    { key: "tools", label: "Tools", tokens: a?.tool_definitions_tokens ?? 0, color: "bg-composition-tools" },
    { key: "history", label: "History", tokens: a?.history_messages_tokens ?? 0, color: "bg-composition-history" },
    { key: "current", label: "Current", tokens: a?.current_message_tokens ?? 0, color: "bg-composition-current" },
  ];

  return (
    <section>
      <PanelHeader
        label="Composition"
        extra={
          <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
            estimate
          </span>
        }
      />
      {total === 0 ? (
        <div className="h-2 w-full bg-surface" />
      ) : (
        <button
          type="button"
          onClick={() => onSegmentClick?.("composition")}
          className="flex h-2 w-full overflow-hidden"
        >
          {segments.map((seg) =>
            seg.tokens > 0 ? (
              <div
                key={seg.key}
                className={`${seg.color} transition-all duration-300`}
                style={{ width: `${(seg.tokens / total) * 100}%` }}
                title={`${seg.label}: ${seg.tokens.toLocaleString()} tokens`}
              />
            ) : null,
          )}
        </button>
      )}
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
        {segments.map((seg) => (
          <button
            key={seg.key}
            type="button"
            onClick={() => onSegmentClick?.(seg.key)}
            className="flex items-center gap-1.5 text-text-tertiary hover:text-text-secondary"
          >
            <div className={`h-1.5 w-1.5 ${seg.color}`} />
            <span className="font-mono-display text-[10px] uppercase tracking-wider">
              {seg.label}
            </span>
            <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
              {seg.tokens.toLocaleString()}
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}
