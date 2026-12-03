import { useEffect, useReducer } from "react";

import { api, WS_URL } from "../lib/api";
import type {
  ActivityEvent,
  CaseSummary,
  ChaosEvent,
  FeedStatus,
  PricePoint,
  ServerMessage,
  Snapshot,
  Stats,
  SystemInfo,
  Tick,
} from "../lib/types";

export type Connection = "connecting" | "live" | "polling" | "offline";

export interface LiveState {
  connection: Connection;
  prices: Record<string, number>;
  priceHistory: Record<string, PricePoint[]>;
  market: Tick[];
  activity: ActivityEvent[];
  cases: CaseSummary[];
  stats: Stats | null;
  system: SystemInfo | null;
  feed: FeedStatus;
  mode: string;
  shock: string[];
  chaos: ChaosEvent | null;
  freshCaseId: string | null;
}

type Action =
  | { type: "connection"; value: Connection }
  | { type: "message"; payload: ServerMessage }
  | { type: "polled"; payload: Snapshot };

const MAX_ACTIVITY = 60;
const MAX_MARKET = 30;
const MAX_CASES = 150;
const MAX_HISTORY = 150;

const initial: LiveState = {
  connection: "connecting",
  prices: {},
  priceHistory: {},
  market: [],
  activity: [],
  cases: [],
  stats: null,
  system: null,
  feed: { source: "starting", connected: false, live: false },
  mode: "live",
  shock: [],
  chaos: null,
  freshCaseId: null,
};

function fromSnapshot(state: LiveState, snapshot: Snapshot): LiveState {
  return {
    ...state,
    prices: snapshot.prices,
    priceHistory: snapshot.price_history,
    market: [...snapshot.market].reverse().slice(0, MAX_MARKET),
    activity: [...snapshot.activity].reverse().slice(0, MAX_ACTIVITY),
    cases: snapshot.cases,
    stats: snapshot.stats,
    system: snapshot.system,
    feed: snapshot.feed,
    mode: snapshot.mode,
    shock: snapshot.shock,
    chaos: snapshot.chaos ?? state.chaos,
  };
}

function upsertCase(cases: CaseSummary[], incoming: CaseSummary): CaseSummary[] {
  const index = cases.findIndex((item) => item.id === incoming.id);
  if (index === -1) return [incoming, ...cases].slice(0, MAX_CASES);
  const next = cases.slice();
  next[index] = incoming;
  return next;
}

function reducer(state: LiveState, action: Action): LiveState {
  if (action.type === "connection") {
    return state.connection === action.value ? state : { ...state, connection: action.value };
  }
  if (action.type === "polled") {
    return { ...fromSnapshot(state, action.payload), connection: "polling" };
  }
  const message = action.payload;
  switch (message.type) {
    case "snapshot":
      return fromSnapshot(state, message);
    case "batch": {
      const history: Record<string, PricePoint[]> = { ...state.priceHistory };
      for (const [symbol, value] of Object.entries(message.prices)) {
        const points = history[symbol] ?? [];
        history[symbol] = [...points, [message.ts, value] as PricePoint].slice(-MAX_HISTORY);
      }
      return {
        ...state,
        prices: message.prices,
        priceHistory: history,
        market: [...message.market.slice().reverse(), ...state.market].slice(0, MAX_MARKET),
        activity: [...message.activity.slice().reverse(), ...state.activity].slice(0, MAX_ACTIVITY),
        feed: message.feed,
        mode: message.mode,
        shock: message.shock,
      };
    }
    case "case": {
      const known = state.cases.some((item) => item.id === message.case.id);
      return {
        ...state,
        cases: upsertCase(state.cases, message.case),
        freshCaseId: known ? state.freshCaseId : message.case.id,
      };
    }
    case "stats":
      return { ...state, stats: message.stats, system: message.system };
    case "chaos":
      return { ...state, chaos: { scenario: message.scenario, label: message.label, ts: message.ts } };
    default:
      return state;
  }
}

/**
 * Live connection to the backend: WebSocket first, automatic fallback to polling
 * GET /api/snapshot when sockets are blocked (some corporate networks do that).
 */
export function useLive(): LiveState {
  const [state, dispatch] = useReducer(reducer, initial);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let disposed = false;
    let failures = 0;
    let retryTimer: number | undefined;
    let pingTimer: number | undefined;
    let pollTimer: number | undefined;

    const poll = async () => {
      try {
        dispatch({ type: "polled", payload: await api.snapshot() });
      } catch {
        dispatch({ type: "connection", value: "offline" });
      }
    };

    const startPolling = () => {
      if (pollTimer !== undefined) return;
      void poll();
      pollTimer = window.setInterval(() => void poll(), 2_500);
    };

    const stopPolling = () => {
      if (pollTimer === undefined) return;
      window.clearInterval(pollTimer);
      pollTimer = undefined;
    };

    const connect = () => {
      if (disposed) return;
      socket = new WebSocket(WS_URL);
      const current = socket;

      current.onopen = () => {
        failures = 0;
        stopPolling();
        dispatch({ type: "connection", value: "live" });
        pingTimer = window.setInterval(() => {
          if (current.readyState === WebSocket.OPEN) current.send("ping");
        }, 25_000);
      };

      current.onmessage = (event: MessageEvent) => {
        try {
          dispatch({ type: "message", payload: JSON.parse(String(event.data)) as ServerMessage });
        } catch {
          // ignore a malformed frame rather than drop the connection
        }
      };

      current.onclose = () => {
        if (pingTimer !== undefined) window.clearInterval(pingTimer);
        if (disposed) return;
        failures += 1;
        if (failures >= 2) startPolling();
        retryTimer = window.setTimeout(connect, Math.min(1_000 * 2 ** failures, 15_000));
      };

      current.onerror = () => {
        current.close();
      };
    };

    connect();

    return () => {
      disposed = true;
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
      if (pingTimer !== undefined) window.clearInterval(pingTimer);
      stopPolling();
      socket?.close();
    };
  }, []);

  return state;
}
