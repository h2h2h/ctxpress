import { useEffect, useRef, useState } from "react";
import { useSessionsStore } from "../store/sessions";

function formatUptime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

interface PendingInfo {
  count: number;
  firstRequestId: string | null;
}

export default function Header(props?: { pendingCount?: number }) {
  const pendingCount = props?.pendingCount;
  const health = useSessionsStore((s) => s.health);
  const [pending, setPending] = useState<PendingInfo>({
    count: pendingCount ?? 0,
    firstRequestId: null,
  });
  const pollRef = useRef(false);

  useEffect(() => {
    if (pendingCount !== undefined) {
      setPending({ count: pendingCount, firstRequestId: null });
      return;
    }

    pollRef.current = true;
    let timer: ReturnType<typeof setInterval>;

    async function poll() {
      try {
        const res = await fetch("/_api/hitl/pending");
        if (!res.ok) return;
        const data = await res.json();
        const list: { request_id: string }[] = data.pending ?? [];
        if (pollRef.current) {
          setPending({
            count: list.length,
            firstRequestId: list[0]?.request_id ?? null,
          });
        }
      } catch {
        // ignore
      }
    }

    poll();
    timer = setInterval(poll, 5000);
    return () => {
      pollRef.current = false;
      clearInterval(timer);
    };
  }, [pendingCount]);

  const uptime =
    health && health.uptime_seconds > 0
      ? formatUptime(health.uptime_seconds)
      : "";

  return (
    <header className="flex items-center justify-between border-b border-border px-4 py-1.5">
      <a href="/_ui/" className="font-mono-display text-xs uppercase tracking-wider text-text-secondary no-underline">
        ctxpress
      </a>
      <div className="flex items-center gap-3">
        {pending.count > 0 && (
          pending.firstRequestId ? (
            <a
              href={`/_ui/pending/${encodeURIComponent(pending.firstRequestId)}`}
              className="font-mono-display text-[10px] uppercase text-text-tertiary hover:text-text-secondary no-underline"
            >
              {pending.count} pending
            </a>
          ) : (
            <span className="font-mono-display text-[10px] uppercase text-text-tertiary">
              {pending.count} pending
            </span>
          )
        )}
        {uptime && (
          <span className="font-mono-display text-[10px] tabular-nums text-text-quaternary">
            {uptime}
          </span>
        )}
        <span className="font-mono-display text-[10px] text-text-quaternary">
          v{health?.version ?? "0.2.0"}
        </span>
      </div>
    </header>
  );
}
