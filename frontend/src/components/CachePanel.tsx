import { useSessionsStore } from "../store/sessions";

export default function CachePanel() {
  const detail = useSessionsStore((s) => s.turnDetail);

  const u = detail?.usage;
  const hit = u?.cache_read_input_tokens ?? 0;
  const create = u?.cache_creation_input_tokens ?? 0;
  const fresh = u?.input_tokens ?? 0;
  const total = hit + create + fresh;
  const hitPct = total > 0 ? Math.round((hit / total) * 100) : 0;

  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-500">
        Cache
      </h3>
      <div className="flex gap-4 text-sm">
        <span className="text-green-400">
          Hit {hit.toLocaleString()} ({hitPct}%)
        </span>
        <span className="text-yellow-400">
          Create {create.toLocaleString()}
        </span>
        <span className="text-red-400">
          Fresh {fresh.toLocaleString()}
        </span>
      </div>
    </section>
  );
}
