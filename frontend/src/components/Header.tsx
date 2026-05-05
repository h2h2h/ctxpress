export default function Header() {
  return (
    <header className="flex items-center justify-between border-b border-gray-800 px-4 py-2 text-sm">
      <div className="flex items-center gap-3">
        <span className="font-semibold text-white">ctxpress · monitor</span>
        <span className="text-gray-500">|</span>
        <span className="text-gray-400">
          Sessions: <span className="text-gray-200">0</span>
        </span>
        <span className="text-gray-400">
          Turns: <span className="text-gray-200">0</span>
        </span>
      </div>
      <span className="text-gray-500">v0.1.5</span>
    </header>
  );
}
