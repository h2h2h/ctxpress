export default function Tooltip({
  text,
  focusable,
  children,
}: {
  text: string;
  focusable?: boolean;
  children: React.ReactNode;
}) {
  return (
    <span
      className="group/tooltip relative inline-flex"
      {...(focusable ? { tabIndex: 0 } : undefined)}
    >
      {children}
      <span
        role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-1 -translate-x-1/2 whitespace-nowrap rounded border border-border bg-bg px-2 py-1 font-mono-display text-[10px] text-text-tertiary opacity-0 shadow-lg transition-opacity group-hover/tooltip:opacity-100 group-focus-within/tooltip:opacity-100"
      >
        {text}
      </span>
    </span>
  );
}
