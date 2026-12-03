import { clock, describeActivity, KIND_LABELS } from "../lib/format";
import type { ActivityEvent } from "../lib/types";
import { EmptyState, Panel } from "./ui";

export function ActivityStream({ events }: { events: ActivityEvent[] }) {
  return (
    <Panel title="Account activity" aside={<span className="text-xs text-muted">simulated traders</span>}>
      {events.length === 0 ? (
        <EmptyState>Activity appears here a few seconds after the dashboard connects.</EmptyState>
      ) : (
        <ol className="scroll-quiet max-h-[640px] overflow-y-auto">
          {events.map((event) => (
            <li key={event.id} className="border-b border-line/70 px-4 py-2 last:border-b-0">
              <div className="flex items-baseline justify-between gap-2 text-xs text-muted">
                <span className="font-mono">{event.account_id}</span>
                <span className="figures">{clock(event.ts)}</span>
              </div>
              <p className="mt-0.5 text-sm leading-snug">
                <span className="mr-1.5 text-muted">{KIND_LABELS[event.kind] ?? event.kind}</span>
                {describeActivity(event)}
              </p>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}
