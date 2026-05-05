import Header from "./components/Header";
import SessionList from "./components/SessionList";
import BudgetBar from "./components/BudgetBar";
import CompositionPanel from "./components/CompositionPanel";
import CachePanel from "./components/CachePanel";
import TurnTable from "./components/TurnTable";
import { useSessionsStore } from "./store/sessions";

export default function App() {
  const selectedSessionId = useSessionsStore((s) => s.selectedSessionId);

  return (
    <div className="flex h-screen flex-col">
      <Header />
      <div className="flex flex-1 overflow-hidden">
        <SessionList />
        <main className="flex flex-1 flex-col overflow-auto p-4">
          {selectedSessionId ? (
            <>
              <div className="mb-4 text-sm text-gray-400">
                Select a turn to inspect
              </div>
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
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center text-gray-600">
              Select a session to view details
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
