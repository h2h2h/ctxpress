import { useSessionsStore } from "../store/sessions";
import PanelHeader from "./PanelHeader";
import Tooltip from "./Tooltip";

interface Segment {
  key: string;
  label: string;
  tokens: number;
  color: string;
  tooltip: string;
}

const SEGMENT_TOOLTIPS: Record<string, string> = {
  system: "System prompt blocks token estimate",
  tools: "Tool definitions token estimate",
  history: "Previous/history messages token estimate",
  current: "Latest/current user message token estimate",
};

export default function CompositionStrip({
  onSegmentClick,
}: {
  onSegmentClick?: (key: string) => void;
}) {
  const detail = useSessionsStore((s) => s.turnDetail);

  const a = detail?.analysis;
  const total = a?.total_tokens ?? 0;

  const segments: Segment[] = [
    { key: "system", label: "System", tokens: a?.system_tokens ?? 0, color: "bg-composition-system", tooltip: SEGMENT_TOOLTIPS["system"]! },
    { key: "tools", label: "Tools", tokens: a?.tool_definitions_tokens ?? 0, color: "bg-composition-tools", tooltip: SEGMENT_TOOLTIPS["tools"]! },
    { key: "history", label: "History", tokens: a?.history_messages_tokens ?? 0, color: "bg-composition-history", tooltip: SEGMENT_TOOLTIPS["history"]! },
    { key: "current", label: "Current", tokens: a?.current_message_tokens ?? 0, color: "bg-composition-current", tooltip: SEGMENT_TOOLTIPS["current"]! },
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
        <div className="flex h-2 w-full overflow-hidden">
          {segments.map((seg) =>
            seg.tokens > 0 ? (
              <button
                key={seg.key}
                type="button"
                onClick={() => onSegmentClick?.(seg.key)}
                title={`${seg.label}: ${seg.tokens.toLocaleString()} tokens`}
                className={`${seg.color} cursor-pointer transition-all duration-300`}
                style={{ width: `${(seg.tokens / total) * 100}%` }}
              />
            ) : null,
          )}
        </div>
      )}
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
        {segments.map((seg) => (
          <Tooltip key={seg.key} text={seg.tooltip}>
            <button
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
          </Tooltip>
        ))}
      </div>
    </section>
  );
}
