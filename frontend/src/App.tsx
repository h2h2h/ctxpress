import { useEffect, useRef, useCallback, useState } from "react";
import Header from "./components/Header";
import SessionRail from "./components/SessionRail";
import TokenGauge from "./components/TokenGauge";
import CompositionStrip from "./components/CompositionStrip";
import CacheBar from "./components/CacheBar";
import TurnTimeline from "./components/TurnTimeline";
import InspectorDrawer from "./components/InspectorDrawer";
import { useSessionsStore } from "./store/sessions";
import { createWsClient } from "./api/ws";

export type InspectorFocus = "system" | "tools" | "messages" | "cache" | null;

export default function App() {
  const init = useSessionsStore((s) => s.init);
  const refreshFromWs = useSessionsStore((s) => s.refreshFromWs);
  const inspectorTurnId = useSessionsStore((s) => s.inspectorTurnId);
  const selectedSessionId = useSessionsStore((s) => s.selectedSessionId);
  const wsRef = useRef<ReturnType<typeof createWsClient> | null>(null);

  const [inspectorFocus, setInspectorFocus] = useState<InspectorFocus>(null);

  useEffect(() => {
    init();

    wsRef.current = createWsClient({
      onEvent: refreshFromWs,
      onOpen: () => init(),
    });

    return () => {
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [init, refreshFromWs]);

  const openInspectorWithFocus = useCallback(
    (focus: InspectorFocus) => {
      const store = useSessionsStore.getState();
      let turnId = store.inspectorTurnId;
      if (!turnId) {
        const turns = store.turns;
        const latest = turns[turns.length - 1];
        if (latest) {
          turnId = latest.turn_id;
          store.openInspector(turnId);
        }
      }
      setInspectorFocus(focus);
    },
    [],
  );

  const handleCompositionClick = useCallback(
    (key: string) => {
      const focusMap: Record<string, InspectorFocus> = {
        system: "system",
        tools: "tools",
        history: "messages",
        current: "messages",
        composition: null,
      };
      openInspectorWithFocus(focusMap[key] ?? null);
    },
    [openInspectorWithFocus],
  );

  const handleCacheClick = useCallback(() => {
    openInspectorWithFocus("cache");
  }, [openInspectorWithFocus]);

  return (
    <div className="flex h-screen flex-col bg-bg text-text-primary">
      <Header />
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <SessionRail />
        <div className="flex min-h-0 min-w-0 flex-1">
          <main className="min-w-0 flex-1 overflow-y-auto">
            {selectedSessionId ? (
              <div className="space-y-4 p-4">
                <TokenGauge />
                <CompositionStrip onSegmentClick={handleCompositionClick} />
                <CacheBar onClick={handleCacheClick} />
                <TurnTimeline />
              </div>
            ) : (
              <div className="flex flex-1 items-center justify-center p-4">
                <div className="text-center">
                  <p className="font-mono-display text-sm uppercase tracking-widest text-text-quaternary">
                    ctxpress
                  </p>
                  <p className="mt-2 font-mono-display text-[10px] uppercase tracking-wider text-text-quaternary">
                    Send a request to see context data
                  </p>
                </div>
              </div>
            )}
          </main>
          {inspectorTurnId && (
            <InspectorDrawer focus={inspectorFocus} onFocusDone={() => setInspectorFocus(null)} />
          )}
        </div>
      </div>
    </div>
  );
}
