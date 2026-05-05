export default function CachePanel() {
  const hit = 0;
  const miss = 0;

  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-500">
        Cache
      </h3>
      <div className="flex gap-4 text-sm">
        <span className="text-green-400">
          ✓ {hit.toLocaleString()} ({hit + miss > 0 ? Math.round((hit / (hit + miss)) * 100) : 0}%)
        </span>
        <span className="text-red-400">✗ {miss.toLocaleString()}</span>
      </div>
    </section>
  );
}
