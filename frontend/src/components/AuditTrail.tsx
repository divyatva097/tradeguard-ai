import { useEffect, useState } from "react";
import type { ChangeEvent } from "react";

import { api } from "../lib/api";
import { dateTime, shortHash } from "../lib/format";
import type { AuditEntry, ChainVerdict } from "../lib/types";
import { EmptyState, Panel } from "./ui";

const PAGE = 50;

function compact(detail: Record<string, unknown>): string {
  return Object.entries(detail)
    .filter(([, value]) => value !== null && value !== undefined && value !== "")
    .map(([key, value]) => `${key}: ${typeof value === "object" ? JSON.stringify(value) : String(value)}`)
    .join(", ");
}

export function AuditTrail({ onOpenCase }: { onOpenCase: (id: string) => void }) {
  const [search, setSearch] = useState("");
  const [applied, setApplied] = useState("");
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [verdict, setVerdict] = useState<ChainVerdict | null>(null);
  const [verifying, setVerifying] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setApplied(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .audit({ q: applied || undefined, limit: PAGE, offset: 0 })
      .then((page) => {
        if (cancelled) return;
        setEntries(page.items);
        setTotal(page.total);
      })
      .catch((problem: unknown) => {
        if (!cancelled) setError(problem instanceof Error ? problem.message : "The audit trail could not be loaded");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [applied]);

  const loadMore = async () => {
    setLoading(true);
    try {
      const page = await api.audit({ q: applied || undefined, limit: PAGE, offset: entries.length });
      setEntries((current) => [...current, ...page.items]);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "More entries could not be loaded");
    } finally {
      setLoading(false);
    }
  };

  const verify = async () => {
    setVerifying(true);
    try {
      setVerdict(await api.verifyAudit());
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "The chain could not be verified");
    } finally {
      setVerifying(false);
    }
  };

  return (
    <Panel
      title="Compliance audit trail"
      aside={
        <button
          type="button"
          onClick={() => void verify()}
          disabled={verifying}
          className="rounded border border-ink px-3 py-1.5 text-sm font-medium hover:bg-ink hover:text-paper disabled:opacity-50"
        >
          {verifying ? "Verifying…" : "Verify hash chain"}
        </button>
      }
    >
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
        <label className="min-w-[240px] flex-1 text-sm">
          <span className="sr-only">Search the audit trail</span>
          <input
            type="search"
            value={search}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setSearch(event.target.value)}
            placeholder="Search by case, account, event or any detail, for example FREEZE or ACC-1015"
            className="w-full rounded border border-line bg-paper px-3 py-2 text-sm"
          />
        </label>
        <p className="figures text-sm text-muted">{loading ? "Searching…" : `${total} entries`}</p>
      </div>

      {verdict && (
        <p role="status" className={`border-b border-line px-4 py-2.5 text-sm ${verdict.valid ? "bg-agent-soft text-agent" : "bg-alarm-soft text-alarm"}`}>
          {verdict.valid
            ? `Chain intact: ${verdict.checked} entries re-hashed, every link matches the one before it.`
            : `Chain broken at entry ${verdict.broken_at}. An entry was changed after it was written.`}
        </p>
      )}
      {error && (
        <p role="alert" className="border-b border-line bg-alarm-soft px-4 py-2.5 text-sm text-alarm">
          {error}
        </p>
      )}

      {entries.length === 0 && !loading ? (
        <EmptyState>
          {applied ? `Nothing in the audit trail matches "${applied}".` : "The audit trail fills up as soon as the first alert is triaged."}
        </EmptyState>
      ) : (
        <div className="scroll-quiet overflow-x-auto">
          <table className="w-full min-w-[900px] text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-muted">
                <th className="px-4 py-2 font-medium">Time</th>
                <th className="px-2 py-2 font-medium">Event</th>
                <th className="px-2 py-2 font-medium">Actor</th>
                <th className="px-2 py-2 font-medium">Case</th>
                <th className="px-2 py-2 font-medium">Account</th>
                <th className="px-2 py-2 font-medium">Detail</th>
                <th className="px-4 py-2 font-medium">Hash</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr key={entry.id} className="border-b border-line/70 align-top">
                  <td className="figures whitespace-nowrap px-4 py-2 text-muted">{dateTime(entry.ts)}</td>
                  <td className="whitespace-nowrap px-2 py-2 font-medium">{entry.event.replace(/_/g, " ").toLowerCase()}</td>
                  <td className="whitespace-nowrap px-2 py-2">{entry.actor}</td>
                  <td className="whitespace-nowrap px-2 py-2">
                    {entry.case_id ? (
                      <button
                        type="button"
                        onClick={() => onOpenCase(entry.case_id as string)}
                        className="font-mono text-xs text-agent underline underline-offset-2"
                      >
                        {entry.case_id}
                      </button>
                    ) : (
                      <span className="text-muted">none</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-2 py-2 font-mono text-xs">{entry.account_id ?? ""}</td>
                  <td className="max-w-[420px] break-words px-2 py-2 text-ink-soft">{compact(entry.detail)}</td>
                  <td className="whitespace-nowrap px-4 py-2 font-mono text-xs text-muted" title={entry.hash}>
                    {shortHash(entry.hash)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {entries.length < total && (
        <div className="border-t border-line px-4 py-3">
          <button
            type="button"
            onClick={() => void loadMore()}
            disabled={loading}
            className="rounded border border-line px-3 py-1.5 text-sm hover:bg-paper disabled:opacity-50"
          >
            Load 50 more
          </button>
        </div>
      )}
    </Panel>
  );
}
