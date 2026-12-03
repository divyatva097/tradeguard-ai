import { useEffect, useState } from "react";

import { ActivityStream } from "./components/ActivityStream";
import { AuditTrail } from "./components/AuditTrail";
import { AutonomyMeter } from "./components/AutonomyMeter";
import { CaseFile } from "./components/CaseFile";
import { CaseList } from "./components/CaseList";
import { Header } from "./components/Header";
import { MemoryPanel } from "./components/MemoryPanel";
import { useLive } from "./hooks/useLive";

type Tab = "desk" | "audit" | "memory";

const TABS: { id: Tab; label: string }[] = [
  { id: "desk", label: "Live desk" },
  { id: "audit", label: "Audit trail" },
  { id: "memory", label: "What the agent learned" },
];

function caseFromUrl(): string | null {
  return new URLSearchParams(window.location.search).get("case");
}

export default function App() {
  const live = useLive();
  const [tab, setTab] = useState<Tab>("desk");
  const [selectedId, setSelectedId] = useState<string | null>(caseFromUrl);

  // Open the newest case by default so the trace viewer is never empty.
  const firstId = live.cases[0]?.id;
  useEffect(() => {
    if (selectedId === null && firstId) setSelectedId(firstId);
  }, [selectedId, firstId]);

  const openCase = (id: string) => {
    setSelectedId(id);
    setTab("desk");
  };

  const selected = live.cases.find((item) => item.id === selectedId);

  return (
    <div className="min-h-screen bg-paper text-ink">
      <Header live={live} />

      <main className="mx-auto max-w-[1500px] px-4 pb-12 lg:px-6">
        {live.connection === "offline" && (
          <p role="alert" className="mt-4 rounded border border-human-bright bg-human-soft px-4 py-3 text-sm">
            The dashboard cannot reach the backend. A free-tier server sleeps when idle and needs up to a minute to
            wake; this page reconnects on its own.
          </p>
        )}

        <AutonomyMeter stats={live.stats} system={live.system} />

        <nav className="mb-4 flex gap-1 overflow-x-auto border-b border-line" aria-label="Views">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              aria-current={tab === item.id ? "page" : undefined}
              className={`-mb-px whitespace-nowrap border-b-2 px-3.5 py-2.5 text-[15px] ${
                tab === item.id ? "border-ink font-semibold" : "border-transparent text-muted hover:text-ink"
              }`}
            >
              {item.label}
            </button>
          ))}
        </nav>

        {tab === "desk" && (
          <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] xl:grid-cols-[270px_minmax(0,1fr)_minmax(0,480px)]">
            <div className="order-3 lg:col-span-2 xl:order-1 xl:col-span-1">
              <ActivityStream events={live.activity} />
            </div>
            <div className="order-1 xl:order-2">
              <CaseList cases={live.cases} selectedId={selectedId} freshId={live.freshCaseId} onSelect={setSelectedId} />
            </div>
            <div className="order-2 xl:order-3">
              <CaseFile caseId={selectedId} summary={selected} system={live.system} />
            </div>
          </div>
        )}
        {tab === "audit" && <AuditTrail onOpenCase={openCase} />}
        {tab === "memory" && <MemoryPanel refreshKey={live.stats?.memory_count ?? 0} onOpenCase={openCase} />}

        <footer className="mt-10 border-t border-line pt-4 text-sm text-muted">
          <p>
            Market prices are real. Trader accounts, orders and money movements are simulated; no real customer is
            monitored here.
            {live.system && (
              <>
                {" "}
                Running version {live.system.version} on {live.system.store} and {live.system.bus}, Slack{" "}
                {live.system.slack ? "connected" : "not connected"}.
              </>
            )}
          </p>
        </footer>
      </main>
    </div>
  );
}
