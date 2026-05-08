import { useCallback, useEffect, useState } from "react";
import Header from "./Header";
import PendingEditor from "./PendingEditor";

function parsePendingId(): string | null {
  const match = window.location.pathname.match(/^\/_ui\/pending\/([^/]+)$/);
  return match?.[1] ?? null;
}

export default function PendingEditorPage() {
  const [pendingId, setPendingId] = useState<string | null>(parsePendingId);
  const [pendingList, setPendingList] = useState<
    { request_id: string; elapsed_seconds: number }[]
  >([]);

  const goBack = useCallback(() => {
    window.location.href = "/_ui/";
  }, []);

  useEffect(() => {
    const onPopState = () => {
      setPendingId(parsePendingId());
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setInterval>;

    async function poll() {
      try {
        const res = await fetch("/_api/hitl/pending");
        if (!res.ok) return;
        const data = await res.json();
        if (active) {
          setPendingList(data.pending ?? []);
        }
      } catch {
        // ignore
      }
    }

    poll();
    timer = setInterval(poll, 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  return (
    <div className="flex h-screen flex-col bg-bg text-text-primary">
      <Header pendingCount={pendingList.length} />
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <div className="flex min-h-0 min-w-0 flex-1">
          <main className="min-w-0 flex-1 overflow-y-auto">
            {pendingId ? (
              <PendingEditor requestId={pendingId} />
            ) : (
              <div className="flex flex-1 items-center justify-center p-4">
                <div className="text-center">
                  <p className="font-mono-display text-sm uppercase tracking-widest text-text-quaternary">
                    No pending request selected
                  </p>
                  <div className="mt-3">
                    <button
                      type="button"
                      onClick={goBack}
                      className="font-mono-display text-[10px] uppercase text-text-tertiary hover:text-text-secondary"
                    >
                      Back to dashboard
                    </button>
                  </div>
                </div>
              </div>
            )}
          </main>
        </div>
      </div>
    </div>
  );
}
