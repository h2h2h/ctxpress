import { useSessionsStore } from "../store/sessions";
import PanelHeader from "./PanelHeader";
import Tooltip from "./Tooltip";

const CACHE_TOOLTIPS: Record<string, string> = {
  hit: "Provider prompt cache read tokens",
  create: "Tokens written into provider prompt cache",
  fresh: "Uncached input tokens",
};

export default function CacheBar() {
  const detail = useSessionsStore((s) => s.turnDetail);

  const u = detail?.usage;
  const hit = u?.cache_read_input_tokens ?? 0;
  const create = u?.cache_creation_input_tokens ?? 0;
  const fresh = u?.input_tokens ?? 0;
  const total = hit + create + fresh;
  const hitPct = total > 0 ? Math.round((hit / total) * 100) : 0;

  return (
    <section>
      <PanelHeader label="Cache" />
      {total === 0 ? (
        <div className="font-mono-display text-[10px] uppercase text-text-quaternary">
          No usage data
        </div>
      ) : (
        <>
          <div className="flex h-2 w-full overflow-hidden">
            {hit > 0 && (
              <div
                className="bg-cache-hit transition-all duration-300"
                style={{ width: `${(hit / total) * 100}%` }}
              />
            )}
            {create > 0 && (
              <div
                className="bg-cache-create transition-all duration-300"
                style={{ width: `${(create / total) * 100}%` }}
              />
            )}
            {fresh > 0 && (
              <div
                className="bg-cache-fresh transition-all duration-300"
                style={{ width: `${(fresh / total) * 100}%` }}
              />
            )}
          </div>
          <div className="mt-2 flex gap-x-4">
            <Tooltip text={CACHE_TOOLTIPS["hit"]!} focusable>
              <span className="flex items-center gap-1.5">
                <span className="inline-block h-1.5 w-1.5 bg-cache-hit" />
                <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-tertiary">
                  Hit
                </span>
                <span className="font-mono-display text-[10px] tabular-nums text-text-primary">
                  {hit.toLocaleString()}
                </span>
                <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
                  ({hitPct}%)
                </span>
              </span>
            </Tooltip>
            <Tooltip text={CACHE_TOOLTIPS["create"]!} focusable>
              <span className="flex items-center gap-1.5">
                <span className="inline-block h-1.5 w-1.5 bg-cache-create" />
                <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-tertiary">
                  Create
                </span>
                <span className="font-mono-display text-[10px] tabular-nums text-text-primary">
                  {create.toLocaleString()}
                </span>
              </span>
            </Tooltip>
            <Tooltip text={CACHE_TOOLTIPS["fresh"]!} focusable>
              <span className="flex items-center gap-1.5">
                <span className="inline-block h-1.5 w-1.5 bg-cache-fresh" />
                <span className="font-mono-display text-[10px] uppercase tracking-wider text-text-tertiary">
                  Fresh
                </span>
                <span className="font-mono-display text-[10px] tabular-nums text-text-primary">
                  {fresh.toLocaleString()}
                </span>
              </span>
            </Tooltip>
          </div>
        </>
      )}
    </section>
  );
}
