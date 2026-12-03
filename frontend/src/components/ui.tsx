import type { ReactNode } from "react";

import { STATUS_LABELS } from "../lib/format";
import type { CaseStatus, PricePoint, Severity } from "../lib/types";

export function Panel({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="flex min-h-0 flex-col rounded-md border border-line bg-panel">
      <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-3">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        {aside}
      </header>
      {children}
    </section>
  );
}

const STATUS_STYLE: Record<CaseStatus, string> = {
  auto_resolved: "bg-agent-soft text-agent",
  pending_review: "bg-human-soft text-human",
  human_resolved: "bg-ink text-paper",
  expired: "bg-paper text-muted",
};

export function StatusPill({ status }: { status: CaseStatus }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_STYLE[status]}`}>
      {STATUS_LABELS[status]}
    </span>
  );
}

const SEVERITY_FILL: Record<Severity, number> = { low: 1, medium: 2, high: 3, critical: 4 };

/** Four bars; more filled bars means more severe. Readable without relying on colour. */
export function SeverityMark({ severity }: { severity: Severity }) {
  const filled = SEVERITY_FILL[severity] ?? 1;
  const tone = filled >= 3 ? "bg-alarm" : filled === 2 ? "bg-human-bright" : "bg-muted";
  return (
    <span className="inline-flex items-end gap-[2px]" role="img" aria-label={`${severity} severity`} title={`${severity} severity`}>
      {[1, 2, 3, 4].map((level) => (
        <span
          key={level}
          className={`w-[3px] rounded-[1px] ${level <= filled ? tone : "bg-line"}`}
          style={{ height: `${4 + level * 3}px` }}
        />
      ))}
    </span>
  );
}

export function Sparkline({
  points,
  width = 96,
  height = 26,
  stroke = "currentColor",
}: {
  points: PricePoint[];
  width?: number;
  height?: number;
  stroke?: string;
}) {
  if (points.length < 2) {
    return <svg width={width} height={height} aria-hidden="true" />;
  }
  const values = points.map((point) => point[1]);
  const min = Math.min(...values);
  const span = Math.max(...values) - min || 1;
  const path = points
    .map((point, index) => {
      const x = (index / (points.length - 1)) * width;
      const y = height - 2 - ((point[1] - min) / span) * (height - 4);
      return `${index === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <path d={path} fill="none" stroke={stroke} strokeWidth={1.5} strokeLinejoin="round" />
    </svg>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="px-4 py-8 text-sm leading-relaxed text-muted">{children}</p>;
}

export function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre className="scroll-quiet max-h-64 overflow-auto rounded border border-line bg-paper p-3 font-mono text-xs leading-relaxed">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
