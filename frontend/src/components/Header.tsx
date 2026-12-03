import { useState } from "react";

import type { Connection, LiveState } from "../hooks/useLive";
import { api } from "../lib/api";
import { clock, price } from "../lib/format";
import { Sparkline } from "./ui";

const CONNECTION_TEXT: Record<Connection, string> = {
  connecting: "Connecting to the backend",
  live: "Live over WebSocket",
  polling: "Live over polling (WebSocket blocked)",
  offline: "Backend unreachable, retrying",
};

const SCENARIOS = [
  { id: "market_manipulation", label: "Simulate market manipulation" },
  { id: "flash_crash", label: "Simulate flash crash" },
];

function feedText(live: LiveState): string {
  const source = live.feed.source;
  if (source === "binance" || source === "binance-vision") return "Prices: Binance, live";
  if (source === "coinbase") return "Prices: Coinbase, live";
  if (source === "synthetic") return "Prices: synthetic feed";
  if (source.startsWith("paused")) return "Price feed paused";
  return "Price feed starting";
}

export function Header({ live }: { live: LiveState }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  const trigger = async (scenario: string) => {
    setBusy(scenario);
    setNotice(null);
    try {
      const result = await api.chaos(scenario);
      setNotice({ tone: "ok", text: `Started: ${result.label}. Watch the cases arrive below.` });
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "The scenario could not start" });
    } finally {
      setBusy(null);
    }
  };

  const symbols = Object.keys(live.prices);
  const online = live.connection === "live" || live.connection === "polling";

  return (
    <header className="bg-ink text-paper">
      <div className="mx-auto flex max-w-[1500px] flex-wrap items-center gap-x-8 gap-y-3 px-4 py-4 lg:px-6">
        <div>
          <p className="wide text-xl font-semibold leading-none tracking-tight">TradeGuard AI</p>
          <p className="mt-1.5 text-sm text-paper/70">Trading surveillance desk, staffed by an agent around the clock</p>
        </div>

        <div className="flex items-center gap-2 text-sm text-paper/80" role="status">
          <span
            className={`inline-block h-2 w-2 rounded-full ${online ? "bg-agent-bright" : "bg-human-bright"}`}
            aria-hidden="true"
          />
          <span>{CONNECTION_TEXT[live.connection]}</span>
          <span className="text-paper/40" aria-hidden="true">|</span>
          <span>{feedText(live)}</span>
          {live.mode === "idle" && <span className="rounded bg-ink-soft px-2 py-0.5 text-xs">Idle mode</span>}
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          {SCENARIOS.map((scenario) => (
            <button
              key={scenario.id}
              type="button"
              disabled={busy !== null || !online}
              onClick={() => void trigger(scenario.id)}
              className="rounded border border-human-bright px-3.5 py-2 text-sm font-medium text-human-bright hover:bg-human-bright hover:text-ink disabled:opacity-50"
            >
              {busy === scenario.id ? "Starting…" : scenario.label}
            </button>
          ))}
        </div>
      </div>

      {notice && (
        <p
          role="status"
          className={`mx-auto max-w-[1500px] px-4 pb-3 text-sm lg:px-6 ${notice.tone === "ok" ? "text-agent-bright" : "text-human-bright"}`}
        >
          {notice.text}
        </p>
      )}

      <div className="border-t border-ink-soft">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-stretch gap-x-8 gap-y-2 px-4 py-3 lg:px-6">
          {symbols.length === 0 && <p className="text-sm text-paper/60">Waiting for the first prices…</p>}
          {symbols.map((symbol) => {
            const shocked = live.shock.includes(symbol);
            return (
              <div key={symbol} className="flex items-center gap-3">
                <div>
                  <p className="text-xs text-paper/60">
                    {symbol}
                    {shocked && <span className="ml-2 rounded bg-alarm px-1.5 py-px text-[11px] text-paper">simulated shock</span>}
                  </p>
                  <p className="figures text-lg font-medium leading-tight">{price(live.prices[symbol] ?? 0)}</p>
                </div>
                <span className={shocked ? "text-human-bright" : "text-agent-bright"}>
                  <Sparkline points={live.priceHistory[symbol] ?? []} />
                </span>
              </div>
            );
          })}

          <ul className="narrow ml-auto hidden min-w-0 flex-1 items-center justify-end gap-x-5 overflow-hidden text-sm text-paper/75 xl:flex" aria-label="Latest market trades">
            {live.market.slice(0, 5).map((tick, index) => (
              <li key={`${tick.ts}-${tick.symbol}-${index}`} className="figures whitespace-nowrap">
                <span className="text-paper/45">{clock(tick.ts)}</span>{" "}
                <span className={tick.side === "buy" ? "text-agent-bright" : "text-human-bright"}>
                  {tick.side === "buy" ? "buy" : "sell"}
                </span>{" "}
                {tick.qty.toFixed(4)} {tick.symbol.replace("USDT", "")} at {price(tick.price)}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </header>
  );
}
