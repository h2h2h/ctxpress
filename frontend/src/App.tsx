import Header from "./components/Header";
import SessionList from "./components/SessionList";
import BudgetBar from "./components/BudgetBar";
import CompositionPanel from "./components/CompositionPanel";
import CachePanel from "./components/CachePanel";
import TurnTable from "./components/TurnTable";

export default function App() {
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
    </div>
  );
}
