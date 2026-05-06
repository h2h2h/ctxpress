import { useSessionsStore } from "../store/sessions";
import PanelHeader from "./PanelHeader";

export default function TokenGauge() {
  const detail = useSessionsStore((s) => s.turnDetail);

  const budget = detail?.budget;
  const used = budget?.used_tokens ?? detail?.analysis.total_tokens ?? 0;
  const total = budget?.context_window ?? 200_000;
  const pct = total > 0 ? (used / total) * 100 : 0;
  const source = budget?.used_source;
  const windowSource = budget?.context_window_source;

  return (
    <section>
      <PanelHeader
        label="Context Window"
        extra={
          <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
            {windowSource ?? ""}
          </span>
        }
      />
      <div className="flex items-baseline gap-2">
        <span className="font-mono-display text-2xl tabular-nums text-text-primary">
          {used.toLocaleString()}
        </span>
        <span className="text-text-tertiary">/</span>
        <span className="font-mono-display text-sm tabular-nums text-text-tertiary">
          {total.toLocaleString()}
        </span>
        {source && (
          <span className="ml-1 text-[10px] uppercase text-text-quaternary">
            {source === "provider_usage" ? "provider" : "estimate"}
          </span>
        )}
      </div>
      <div className="mt-2 h-1 w-full bg-surface-hover">
        <div
          className="h-full bg-text-quaternary transition-all duration-300"
          style={{ width: `${Math.min(pct, 100)}%` }}
        />
      </div>
      <div className="mt-1 text-right font-mono-display text-[10px] tabular-nums text-text-quaternary">
        {pct.toFixed(1)}%
      </div>
    </section>
  );
}
