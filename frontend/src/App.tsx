import { useEffect, useRef } from "react";
import Header from "./components/Header";
import SessionList from "./components/SessionList";
import BudgetBar from "./components/BudgetBar";
import CompositionPanel from "./components/CompositionPanel";
import CachePanel from "./components/CachePanel";
import TurnTable from "./components/TurnTable";
import Inspector from "./components/Inspector";
import { useSessionsStore } from "./store/sessions";
import { createWsClient } from "./api/ws";

export default function App() {
  const init = useSessionsStore((s) => s.init);
  const refreshFromWs = useSessionsStore((s) => s.refreshFromWs);
  const inspectorTurnId = useSessionsStore((s) => s.inspectorTurnId);
  const wsRef = useRef<ReturnType<typeof createWsClient> | null>(null);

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

  return (
    <div className="flex h-screen flex-col">
      <Header />
      <div className="flex flex-1 overflow-hidden">
        <SessionList />
        <main className="flex flex-1 flex-col overflow-auto p-4">
          <div className="mb-4">
            <BudgetBar />
          </div>
          <div className="mb-4">
            <CompositionPanel />
          </div>
          <div className="mb-4">
            <CachePanel />
          </div>
          <TurnTable />
        </main>
      </div>
      {inspectorTurnId && <Inspector />}
    </div>
  );
}
