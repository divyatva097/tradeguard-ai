import { useState } from "react";

import { actionLabel, actionVerb, alertLabel, clock, compactUsd } from "../lib/format";
import type { CaseStatus, CaseSummary } from "../lib/types";
import { EmptyState, Panel, SeverityMark, StatusPill } from "./ui";

type Filter = "all" | CaseStatus;

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "pending_review", label: "Waiting for a human" },
  { id: "auto_resolved", label: "Resolved by agent" },
  { id: "human_resolved", label: "Decided by a human" },
];

function outcome(item: CaseSummary): string {
  if (item.status === "pending_review") return `Agent recommends: ${actionVerb(item.recommended_action).toLowerCase()}`;
  if (item.status === "expired") return "Nobody answered in time; no action taken";
  if (item.learned === "dismissal") return "Cleared from precedent: humans dismissed this pattern before";
  return actionLabel(item.action);
}

export function CaseList({
  cases,
  selectedId,
  freshId,
  onSelect,
}: {
  cases: CaseSummary[];
  selectedId: string | null;
  freshId: string | null;
  onSelect: (id: string) => void;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const visible = filter === "all" ? cases : cases.filter((item) => item.status === filter);
  const waiting = cases.filter((item) => item.status === "pending_review").length;

  return (
    <Panel
      title="Cases"
      aside={
        <div className="flex flex-wrap gap-1" role="tablist" aria-label="Filter cases">
          {FILTERS.map((option) => (
            <button
              key={option.id}
              type="button"
              role="tab"
              aria-selected={filter === option.id}
              onClick={() => setFilter(option.id)}
              className={`rounded px-2.5 py-1 text-sm ${filter === option.id ? "bg-ink text-paper" : "text-muted hover:bg-paper"}`}
            >
              {option.label}
              {option.id === "pending_review" && waiting > 0 && <span className="figures ml-1.5">{waiting}</span>}
            </button>
          ))}
        </div>
      }
    >
      {visible.length === 0 ? (
        <EmptyState>
          {cases.length === 0
            ? "No alerts yet. The simulator injects one every few seconds; press a simulate button above to speed things up."
            : "No cases match this filter."}
        </EmptyState>
      ) : (
        <ul className="scroll-quiet max-h-[640px] overflow-y-auto">
          {visible.map((item) => {
            const selected = item.id === selectedId;
            return (
              <li key={item.id} className={`border-b border-line/70 last:border-b-0 ${item.id === freshId ? "arrive" : ""}`}>
                <button
                  type="button"
                  onClick={() => onSelect(item.id)}
                  aria-current={selected}
                  className={`block w-full border-l-[3px] px-4 py-3 text-left ${
                    selected ? "border-l-ink bg-paper" : "border-l-transparent hover:bg-paper/60"
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <SeverityMark severity={item.severity} />
                    <span className="font-semibold">{alertLabel(item.alert_type)}</span>
                    <span className="font-mono text-xs text-muted">{item.account_id}</span>
                    <span className="ml-auto">
                      <StatusPill status={item.status} />
                    </span>
                  </div>
                  <p className="mt-1.5 text-sm leading-snug">{item.summary}</p>
                  <div className="figures mt-1.5 flex flex-wrap gap-x-4 text-xs text-muted">
                    <span>{outcome(item)}</span>
                    <span className="ml-auto">risk {item.risk_score}</span>
                    {item.exposure_usd > 0 && <span>{compactUsd(item.exposure_usd)} exposed</span>}
                    <span>{clock(item.detected_at)}</span>
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}
