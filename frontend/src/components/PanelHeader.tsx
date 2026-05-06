interface PanelHeaderProps {
  label: string;
  extra?: React.ReactNode;
}

export default function PanelHeader({ label, extra }: PanelHeaderProps) {
  return (
    <div className="flex items-center justify-between px-0 py-2">
      <span className="font-mono-display text-[11px] uppercase tracking-widest text-text-tertiary">
        {label}
      </span>
      {extra}
    </div>
  );
}
