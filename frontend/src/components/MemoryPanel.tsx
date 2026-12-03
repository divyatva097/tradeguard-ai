import { useEffect, useState } from "react";

import { api } from "../lib/api";
import { actionLabel, alertLabel, dateTime, usd } from "../lib/format";
import type { MemoryEntry } from "../lib/types";
import { EmptyState, Panel } from "./ui";

const DECISION_STYLE: Record<string, string> = {
  dismiss: "bg-paper text-ink",
  approve: "bg-agent-soft text-agent",
  freeze: "bg-alarm-soft text-alarm",
};

export function MemoryPanel({ refreshKey, onOpenCase }: { refreshKey: number; onOpenCase: (id: string) => void }) {
  const [entries, setEntries] = useState<MemoryEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .memory()
      .then((result) => {
        if (!cancelled) {
          setEntries(result.items);
          setError(null);
        }
      })
      .catch((problem: unknown) => {
        if (!cancelled) setError(problem instanceof Error ? problem.message : "Memory could not be loaded");
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
      <Panel title="Human decisions the agent remembers">
        {error ? (
          <EmptyState>{error}</EmptyState>
        ) : entries === null ? (
          <EmptyState>Loading…</EmptyState>
        ) : entries.length === 0 ? (
          <EmptyState>
            Nothing yet. Approve, freeze or dismiss an escalated case, in Slack or in the case file, and the decision
            appears here.
          </EmptyState>
        ) : (
          <ul>
            {entries.map((entry) => (
              <li key={entry.id} className="border-b border-line/70 px-4 py-3 last:border-b-0">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${DECISION_STYLE[entry.human_decision] ?? "bg-paper"}`}>
                    {entry.human_decision}
                  </span>
                  <span className="font-semibold">{alertLabel(entry.alert_type)}</span>
                  <span className="font-mono text-xs text-muted">{entry.account_id}</span>
                  <span className="figures ml-auto text-xs text-muted">{dateTime(entry.created_at)}</span>
                </div>
                <p className="mt-1.5 text-sm leading-snug">{entry.summary}</p>
                <p className="figures mt-1 text-xs text-muted">
                  {actionLabel(entry.action_taken)} by {entry.decided_by}, {usd(entry.exposure_usd)} exposed.{" "}
                  <button
                    type="button"
                    onClick={() => onOpenCase(entry.case_id)}
                    className="font-mono text-agent underline underline-offset-2"
                  >
                    {entry.case_id}
                  </button>
                </p>
                {entry.note && <p className="mt-1 text-sm text-ink-soft">Reviewer note: {entry.note}</p>}
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <aside className="rounded-md border border-line bg-panel px-4 py-4 text-sm leading-relaxed">
        <h2 className="text-[15px] font-semibold">How the agent uses this</h2>
        <p className="mt-2">
          Each decision is stored in Postgres as a 256-dimension vector (pgvector). Before scoring a new alert, the
          agent searches for the closest past decisions of the same alert type.
        </p>
        <ul className="mt-3 list-disc space-y-2 pl-5">
          <li>
            Two or more near-identical cases <strong>dismissed</strong> by humans: the agent may clear the next one
            itself, but only at medium severity or lower and at a similar exposure.
          </li>
          <li>
            A near-identical case a human <strong>froze</strong>: the next one always goes to a human, with a freeze
            recommendation.
          </li>
          <li>Anything else is shown to the reviewer and to the LLM as context.</li>
        </ul>
        <p className="mt-3 text-muted">
          The agent never learns to restrict or freeze an account by itself. Those stay human decisions.
        </p>
      </aside>
    </div>
  );
}
