import { useSessionsStore } from "../store/sessions";

export default function BudgetBar() {
  const detail = useSessionsStore((s) => s.turnDetail);

  const budget = detail?.budget;
  const used = budget?.used_tokens ?? detail?.analysis.total_tokens ?? 0;
  const total = budget?.context_window ?? 200_000;
  const pct = total > 0 ? (used / total) * 100 : 0;

  return (
    <section className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="text-gray-400">Context Window</span>
        <span className="text-gray-500">
          {used.toLocaleString()}/{total.toLocaleString()}
        </span>
      </div>
      <div className="h-2 rounded-full bg-gray-800">
        <div
          className="h-full rounded-full bg-blue-500 transition-all"
          style={{ width: `${Math.min(pct, 100)}%` }}
        />
      </div>
    </section>
  );
}
