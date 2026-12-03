import { duration, milliseconds } from "../lib/format";
import type { Stats, SystemInfo, TimelineBucket } from "../lib/types";

function share(part: number, total: number): number {
  return total > 0 ? (part / total) * 100 : 0;
}

function Figure({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div>
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="figures mt-0.5 text-xl font-medium" title={hint}>
        {value}
      </dd>
    </div>
  );
}

/** Cases per minute for the last half hour: teal handled by the agent, amber sent to humans. */
function Throughput({ timeline }: { timeline: TimelineBucket[] }) {
  const buckets = timeline.slice(-30);
  const peak = Math.max(1, ...buckets.map((bucket) => bucket.auto + bucket.escalated));
  const width = 6;
  const height = 44;
  return (
    <figure className="m-0">
      <svg width={30 * (width + 2)} height={height} role="img" aria-label="Cases per minute over the last 30 minutes">
        {buckets.map((bucket, index) => {
          const x = (30 - buckets.length + index) * (width + 2);
          const autoHeight = (bucket.auto / peak) * (height - 2);
          const humanHeight = (bucket.escalated / peak) * (height - 2);
          return (
            <g key={bucket.t}>
              <rect x={x} y={height - autoHeight} width={width} height={autoHeight} className="fill-agent" />
              <rect x={x} y={height - autoHeight - humanHeight} width={width} height={humanHeight} className="fill-human-bright" />
            </g>
          );
        })}
        <line x1={0} x2={30 * (width + 2)} y1={height - 0.5} y2={height - 0.5} className="stroke-line" />
      </svg>
      <figcaption className="mt-1 text-xs text-muted">Cases per minute, last 30 minutes</figcaption>
    </figure>
  );
}

export function AutonomyMeter({ stats, system }: { stats: Stats | null; system: SystemInfo | null }) {
  const total = stats?.total ?? 0;
  const auto = stats?.auto_resolved ?? 0;
  const waiting = stats?.pending_review ?? 0;
  const decided = (stats?.human_resolved ?? 0) + (stats?.expired ?? 0);
  const autoShare = share(auto, total);

  return (
    <section className="py-6" aria-label="Autonomous resolution rate">
      <div className="flex flex-wrap items-end gap-x-10 gap-y-4">
        <div>
          <p className="wide figures text-6xl font-semibold leading-none tracking-tight text-agent">
            {total > 0 ? `${Math.round(autoShare)}%` : "0%"}
          </p>
          <p className="mt-2 max-w-xs text-[15px] leading-snug">
            of alerts resolved by the agent on its own. The rest wait for a person in Slack.
          </p>
        </div>

        <div className="min-w-[260px] flex-1">
          <div className="relative pt-5">
            <span className="absolute top-0 -translate-x-full whitespace-nowrap pr-1.5 text-xs text-muted" style={{ left: "80%" }}>
              design target 80%
            </span>
            <div className="flex h-5 overflow-hidden rounded-sm bg-line" role="img"
                 aria-label={`${auto} resolved by the agent, ${waiting} waiting for a human, ${decided} decided by humans`}>
              <div className="meter-segment bg-agent" style={{ width: `${autoShare}%` }} />
              <div className="meter-segment bg-human-bright" style={{ width: `${share(waiting, total)}%` }} />
              <div className="meter-segment bg-ink" style={{ width: `${share(decided, total)}%` }} />
            </div>
            <span className="absolute bottom-0 top-4 w-px bg-ink" style={{ left: "80%" }} aria-hidden="true" />
          </div>
          <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">
            <li className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-agent" aria-hidden="true" />
              <span className="figures">{auto}</span> resolved by the agent
            </li>
            <li className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-human-bright" aria-hidden="true" />
              <span className="figures">{waiting}</span> waiting for a human
            </li>
            <li className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-ink" aria-hidden="true" />
              <span className="figures">{decided}</span> decided by humans
            </li>
          </ul>
        </div>

        <Throughput timeline={stats?.timeline ?? []} />
      </div>

      <dl className="mt-6 grid grid-cols-2 gap-x-8 gap-y-4 border-t border-line pt-5 sm:grid-cols-3 lg:grid-cols-6">
        <Figure label="Median triage time" value={milliseconds(stats?.triage_ms.p50 ?? 0)}
                hint="From detection to the agent's decision" />
        <Figure label="Slowest 5% take" value={milliseconds(stats?.triage_ms.p95 ?? 0)} hint="95th percentile triage time" />
        <Figure label="Human response" value={stats?.human_response_s.count ? duration(stats.human_response_s.avg) : "no data yet"}
                hint="Average time from escalation to a human decision" />
        <Figure label="Cleared from precedent" value={String(stats?.learned_auto ?? 0)}
                hint="Cases the agent cleared because humans dismissed near-identical ones before" />
        <Figure label="Decisions remembered" value={String(stats?.memory_count ?? 0)}
                hint="Human decisions stored as vectors in pgvector" />
        <Figure
          label="Second opinion"
          value={system?.llm.enabled ? `${stats?.llm_assessed ?? 0} by LLM` : "rules only"}
          hint={system?.llm.enabled ? `${system.llm.provider} ${system.llm.model} (${system.llm.mode})` : "No LLM key configured"}
        />
      </dl>
    </section>
  );
}
