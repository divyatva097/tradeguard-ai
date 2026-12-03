import { useEffect, useState } from "react";
import type { ChangeEvent, ReactNode } from "react";

import { api } from "../lib/api";
import {
  actionLabel,
  actionVerb,
  alertLabel,
  clock,
  dateTime,
  decisionPast,
  milliseconds,
  percent,
  reviewerLabel,
  shortHash,
  usd,
} from "../lib/format";
import type { CaseDetail, CaseSummary, Decision, SystemInfo, TraceStep } from "../lib/types";
import { EmptyState, JsonBlock, Panel, SeverityMark, StatusPill } from "./ui";

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="figures text-[15px] font-medium">{value}</dd>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-line px-4 py-4">
      <h3 className="mb-2.5 text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

/** The agent's run, one row per graph node. Numbered because it really is a sequence. */
function Trace({ steps }: { steps: TraceStep[] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <ol className="space-y-0">
      {steps.map((step, index) => {
        const key = `${step.step}-${index}`;
        const human = step.step === "human_review" || step.step === "notify_human";
        const hasData = Object.keys(step.data ?? {}).length > 0;
        return (
          <li key={key} className="relative pb-4 pl-9 last:pb-0">
            {index < steps.length - 1 && <span className="absolute bottom-0 left-[11px] top-6 w-px bg-line" aria-hidden="true" />}
            <span
              className={`figures absolute left-0 top-0 flex h-6 w-6 items-center justify-center rounded-full text-xs font-semibold ${
                human ? "bg-human-soft text-human" : "bg-agent-soft text-agent"
              }`}
            >
              {index + 1}
            </span>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <p className="text-sm font-semibold">{step.title}</p>
              <p className="figures text-xs text-muted">
                {step.duration_ms > 0 ? `${step.duration_ms.toFixed(1)} ms` : clock(step.at)}
              </p>
            </div>
            <p className="mt-0.5 text-sm leading-snug text-ink-soft">{step.summary}</p>
            {hasData && (
              <button
                type="button"
                onClick={() => setOpen(open === key ? null : key)}
                aria-expanded={open === key}
                className="mt-1 text-xs text-agent underline underline-offset-2"
              >
                {open === key ? "Hide step data" : "Show step data"}
              </button>
            )}
            {open === key && (
              <div className="mt-2">
                <JsonBlock value={step.data} />
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function ReviewBox({
  detail,
  system,
  onDone,
}: {
  detail: CaseDetail;
  system: SystemInfo | null;
  onDone: (updated: CaseDetail) => void;
}) {
  const [reviewer, setReviewer] = useState("guest");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<Decision | null>(null);
  const [error, setError] = useState<string | null>(null);
  const allowed = system?.dashboard_review ?? true;

  const decide = async (decision: Decision) => {
    setBusy(decision);
    setError(null);
    try {
      onDone(await api.review(detail.id, decision, reviewer, note));
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "The decision could not be saved");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="border-t border-human-bright bg-human-soft px-4 py-4">
      <h3 className="text-sm font-semibold text-human">The agent paused here for a human</h3>
      <ul className="mt-2 list-disc space-y-0.5 pl-5 text-sm">
        {detail.escalation_reasons.map((reason) => (
          <li key={reason.code}>{reason.text}</li>
        ))}
      </ul>
      <p className="mt-2 text-sm">
        It recommends: <strong>{actionVerb(detail.recommended_action).toLowerCase()}</strong>.
        {detail.interim_action && <> Meanwhile it has already contained the account: {actionLabel(detail.interim_action).toLowerCase()}.</>}
      </p>
      <p className="mt-2 text-sm text-ink-soft">
        {detail.slack_ts
          ? "The same three buttons are waiting in Slack. Whoever clicks first decides."
          : system?.slack
            ? "Posting to Slack failed for this case, so decide here."
            : "Slack is not connected on this deployment, so decide here."}
      </p>

      {allowed ? (
        <>
          <div className="mt-3 grid gap-2 sm:grid-cols-[140px_1fr]">
            <label className="text-sm">
              <span className="mb-1 block text-xs text-ink-soft">Your name</span>
              <input
                value={reviewer}
                onChange={(event: ChangeEvent<HTMLInputElement>) => setReviewer(event.target.value)}
                maxLength={40}
                className="w-full rounded border border-line bg-panel px-2.5 py-1.5 text-sm"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-xs text-ink-soft">Note for the audit trail (optional)</span>
              <input
                value={note}
                onChange={(event: ChangeEvent<HTMLInputElement>) => setNote(event.target.value)}
                maxLength={500}
                placeholder="Why you decided this way"
                className="w-full rounded border border-line bg-panel px-2.5 py-1.5 text-sm"
              />
            </label>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void decide("approve")}
              className="rounded bg-agent px-3.5 py-2 text-sm font-medium text-panel hover:bg-ink disabled:opacity-50"
            >
              {busy === "approve" ? "Saving…" : `Approve: ${actionVerb(detail.recommended_action).toLowerCase()}`}
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void decide("freeze")}
              className="rounded bg-alarm px-3.5 py-2 text-sm font-medium text-panel hover:bg-ink disabled:opacity-50"
            >
              {busy === "freeze" ? "Saving…" : "Freeze account"}
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void decide("dismiss")}
              className="rounded border border-ink bg-panel px-3.5 py-2 text-sm font-medium hover:bg-ink hover:text-panel disabled:opacity-50"
            >
              {busy === "dismiss" ? "Saving…" : "Dismiss"}
            </button>
          </div>
        </>
      ) : (
        <p className="mt-3 text-sm font-medium">Decisions are taken in Slack on this deployment.</p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-alarm">
          {error}
        </p>
      )}
    </div>
  );
}

function Outcome({ detail }: { detail: CaseDetail }) {
  if (detail.status === "auto_resolved") {
    return (
      <div className="border-t border-agent bg-agent-soft px-4 py-3 text-sm">
        <p className="font-semibold text-agent">Resolved by the agent in {milliseconds(detail.triage_ms)}</p>
        <p className="mt-0.5">
          {actionLabel(detail.action)}.
          {detail.learned === "dismissal" && " Humans dismissed near-identical cases before, so the agent cleared this one itself."}
        </p>
      </div>
    );
  }
  if (detail.status === "expired") {
    return (
      <div className="border-t border-line bg-paper px-4 py-3 text-sm">
        <p className="font-semibold">Review window expired</p>
        <p className="mt-0.5 text-ink-soft">Nobody decided in time. No action was taken and nothing was learned from it.</p>
      </div>
    );
  }
  return (
    <div className="border-t border-ink bg-paper px-4 py-3 text-sm">
      <p className="font-semibold">
        {decisionPast(detail.human_decision)} by {reviewerLabel(detail.resolved_by)}
        {detail.resolved_at ? ` at ${clock(detail.resolved_at)}` : ""}
      </p>
      <p className="mt-0.5">
        {actionLabel(detail.action)}. The decision is stored in the agent's memory for similar alerts.
        {detail.note ? ` Note: ${detail.note}` : ""}
      </p>
    </div>
  );
}

export function CaseFile({
  caseId,
  summary,
  system,
}: {
  caseId: string | null;
  summary: CaseSummary | undefined;
  system: SystemInfo | null;
}) {
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const liveStatus = summary?.status;
  const liveSlack = summary?.slack_ts;

  useEffect(() => {
    if (!caseId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setError(null);
    api
      .caseDetail(caseId)
      .then((loaded) => {
        if (!cancelled) setDetail(loaded);
      })
      .catch((problem: unknown) => {
        if (!cancelled) {
          setDetail(null);
          setError(problem instanceof Error ? problem.message : "The case could not be loaded");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [caseId, liveStatus, liveSlack]);

  if (!caseId) {
    return (
      <Panel title="Case file">
        <EmptyState>Select a case to read how the agent reasoned, step by step.</EmptyState>
      </Panel>
    );
  }
  if (error) {
    return (
      <Panel title="Case file">
        <EmptyState>{error}</EmptyState>
      </Panel>
    );
  }
  if (!detail || detail.id !== caseId) {
    return (
      <Panel title="Case file">
        <EmptyState>Loading the case…</EmptyState>
      </Panel>
    );
  }

  const account = detail.context?.account;
  const total = detail.factors.reduce((sum, factor) => sum + factor.delta, 0);

  return (
    <Panel title="Case file" aside={<span className="font-mono text-xs text-muted">{detail.id}</span>}>
      <div className="scroll-quiet max-h-[640px] overflow-y-auto">
        <div className="px-4 py-4">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <SeverityMark severity={detail.severity} />
            <p className="text-lg font-semibold leading-tight">{alertLabel(detail.alert_type)}</p>
            <span className="ml-auto">
              <StatusPill status={detail.status} />
            </span>
          </div>
          <p className="mt-2 text-[15px] leading-snug">{detail.summary}</p>
          <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
            <Fact label="Risk score" value={`${detail.risk_score} of 100`} />
            <Fact label="Confidence" value={percent(detail.confidence)} />
            <Fact label="Exposure" value={usd(detail.exposure_usd)} />
            <Fact label="Detected" value={dateTime(detail.detected_at)} />
            <Fact label="Account" value={detail.account_id} />
            <Fact label="Tier" value={account?.tier ?? "unknown"} />
            <Fact label="KYC level" value={String(account?.kyc_level ?? "?")} />
            <Fact label="Home country" value={account?.home_country ?? "?"} />
          </dl>
        </div>

        {detail.status === "pending_review" ? (
          <ReviewBox detail={detail} system={system} onDone={setDetail} />
        ) : (
          <Outcome detail={detail} />
        )}

        <Section title="Why this score">
          <p className="mb-3 text-sm leading-relaxed text-ink-soft">{detail.rationale}</p>
          <table className="w-full text-sm">
            <tbody>
              {detail.factors.map((factor, index) => (
                <tr key={`${factor.label}-${index}`} className="border-b border-line/70">
                  <td className="py-1.5 pr-3 leading-snug">{factor.label}</td>
                  <td className={`figures w-14 py-1.5 text-right font-medium ${factor.delta < 0 ? "text-agent" : ""}`}>
                    {factor.delta > 0 ? `+${factor.delta}` : factor.delta}
                  </td>
                </tr>
              ))}
              <tr>
                <td className="py-1.5 pr-3 font-semibold">Risk score</td>
                <td className="figures py-1.5 text-right font-semibold">{Math.max(1, Math.min(99, total))}</td>
              </tr>
            </tbody>
          </table>
          <p className="mt-2 text-xs text-muted">
            {detail.llm?.used
              ? `Second opinion from ${detail.llm.provider} ${detail.llm.model} in ${milliseconds(detail.llm.latency_ms ?? 0)}. It can raise the risk, never lower it.`
              : (detail.llm?.reason ?? "Scored by the rule engine.")}
          </p>
        </Section>

        <Section title="How the agent worked the case">
          <Trace steps={detail.trace} />
        </Section>

        <Section title="Evidence">
          <JsonBlock value={detail.evidence} />
        </Section>

        {detail.rules.length > 0 && (
          <Section title="Rules cross-checked">
            <ul className="space-y-1.5 text-sm">
              {detail.rules.map((rule) => (
                <li key={rule.id} className="leading-snug">
                  <span className="font-mono text-xs">{rule.id}</span> {rule.title}
                  <span className="block text-xs text-muted">{rule.source}</span>
                </li>
              ))}
            </ul>
          </Section>
        )}

        {detail.precedents.length > 0 && (
          <Section title="Similar past human decisions">
            <ul className="space-y-2 text-sm">
              {detail.precedents.map((precedent) => (
                <li key={precedent.id} className="leading-snug">
                  <span className="figures font-medium">{percent(precedent.similarity)} similar</span>, {precedent.human_decision}{" "}
                  by {precedent.decided_by}
                  <span className="block text-xs text-muted">{precedent.summary}</span>
                </li>
              ))}
            </ul>
          </Section>
        )}

        <Section title="Audit trail for this case">
          <ol className="space-y-1.5 text-sm">
            {detail.audit.map((entry) => (
              <li key={entry.id} className="flex flex-wrap items-baseline gap-x-3">
                <span className="figures text-xs text-muted">{clock(entry.ts)}</span>
                <span className="font-medium">{entry.event.replace(/_/g, " ").toLowerCase()}</span>
                <span className="text-muted">{entry.actor}</span>
                <span className="ml-auto font-mono text-xs text-muted" title={entry.hash}>
                  {shortHash(entry.hash)}
                </span>
              </li>
            ))}
          </ol>
        </Section>
      </div>
    </Panel>
  );
}
