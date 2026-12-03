import type { ActivityEvent, CaseStatus, Severity } from "./types";

export const ALERT_LABELS: Record<string, string> = {
  WASH_TRADING: "Wash trading",
  LEVERAGE_SPIKE: "Leverage spike",
  GEO_VELOCITY: "Multi-jurisdiction login",
  API_ABUSE: "API abuse",
  SPOOFING: "Spoofing",
  RAPID_FUND_MOVEMENT: "Rapid fund movement",
};

export const ACTION_LABELS: Record<string, string> = {
  CLEAR_FALSE_POSITIVE: "Cleared as false positive",
  SEND_WARNING: "Warning sent to trader",
  APPLY_RATE_LIMIT: "Rate limit applied",
  REQUIRE_STEP_UP_AUTH: "Step-up login required",
  RESTRICT_ACCOUNT: "Account restricted",
  FREEZE_ACCOUNT: "Account frozen",
};

// The same actions phrased as something still to be done (recommendations, buttons).
export const ACTION_VERBS: Record<string, string> = {
  CLEAR_FALSE_POSITIVE: "Clear as false positive",
  SEND_WARNING: "Send a warning",
  APPLY_RATE_LIMIT: "Apply a rate limit",
  REQUIRE_STEP_UP_AUTH: "Require step-up login",
  RESTRICT_ACCOUNT: "Restrict the account",
  FREEZE_ACCOUNT: "Freeze the account",
};

export const STATUS_LABELS: Record<CaseStatus, string> = {
  auto_resolved: "Resolved by agent",
  pending_review: "Waiting for a human",
  human_resolved: "Decided by a human",
  expired: "Review expired",
};

export const SEVERITY_ORDER: Severity[] = ["low", "medium", "high", "critical"];

export function alertLabel(type: string): string {
  return ALERT_LABELS[type] ?? type;
}

export function actionLabel(action: string | null | undefined): string {
  if (!action) return "No action";
  return ACTION_LABELS[action] ?? action;
}

export function actionVerb(action: string | null | undefined): string {
  if (!action) return "Take no action";
  return ACTION_VERBS[action] ?? action;
}

export function usd(value: number, digits = 0): string {
  return value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function compactUsd(value: number): string {
  if (value >= 1_000_000) return `$${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 10_000) return `$${Math.round(value / 1_000)}k`;
  if (value >= 1_000) return `$${(value / 1_000).toFixed(1)}k`;
  return `$${Math.round(value)}`;
}

export function price(value: number): string {
  return value.toLocaleString("en-US", {
    minimumFractionDigits: value < 1_000 ? 2 : 0,
    maximumFractionDigits: value < 1_000 ? 2 : 0,
  });
}

export function percent(fraction: number, digits = 0): string {
  return `${(fraction * 100).toFixed(digits)}%`;
}

export function milliseconds(value: number): string {
  if (value < 1) return "under 1 ms";
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)} s`;
  return `${Math.round(value)} ms`;
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s`;
  if (seconds < 3_600) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3_600).toFixed(1)} h`;
}

export function clock(value: string | number): string {
  const date = typeof value === "number" ? new Date(value * 1_000) : new Date(value);
  return date.toLocaleTimeString("en-GB", { hour12: false });
}

export function dateTime(value: string): string {
  const date = new Date(value);
  return `${date.toLocaleDateString("en-GB", { day: "2-digit", month: "short" })} ${clock(value)}`;
}

export function shortHash(hash: string | null | undefined): string {
  return hash ? `${hash.slice(0, 10)}…` : "genesis";
}

/** One readable line per raw account event. */
export function describeActivity(event: ActivityEvent): string {
  switch (event.kind) {
    case "trade": {
      const lev = event.leverage ? ` at ${event.leverage}x` : "";
      const versus = event.counterparty_id && event.counterparty_id !== "MKT" ? ` with ${event.counterparty_id}` : "";
      return `${event.side === "buy" ? "Bought" : "Sold"} ${compactUsd(event.notional ?? 0)} ${event.symbol ?? ""}${lev}${versus}`;
    }
    case "order":
      return `Placed ${event.side ?? ""} order ${compactUsd(event.notional ?? 0)} ${event.symbol ?? ""}`;
    case "cancel":
      return `Cancelled order ${event.symbol ?? ""}`;
    case "login":
      return `Logged in from ${event.country ?? "?"} on ${event.device_id ?? "unknown device"}`;
    case "deposit":
      return `Deposited ${usd(event.amount ?? 0)}`;
    case "withdrawal":
      return `Withdrew ${usd(event.amount ?? 0)}${event.destination_new ? " to a new destination" : ""}`;
    case "api_usage":
      return `${event.requests ?? 0} API calls to ${event.endpoint ?? "/"}`;
    default:
      return event.kind;
  }
}

export const KIND_LABELS: Record<string, string> = {
  trade: "Trade",
  order: "Order",
  cancel: "Cancel",
  login: "Login",
  deposit: "Deposit",
  withdrawal: "Withdrawal",
  api_usage: "API",
};

const DECISION_PAST: Record<string, string> = { approve: "Approved", freeze: "Frozen", dismiss: "Dismissed" };

export function decisionPast(decision: string | null | undefined): string {
  return DECISION_PAST[decision ?? ""] ?? "Decided";
}

/** "slack:U123" -> "Slack user U123", "dashboard:maria" -> "maria (dashboard)". */
export function reviewerLabel(resolvedBy: string | null | undefined): string {
  if (!resolvedBy) return "a reviewer";
  const [channel, ...rest] = resolvedBy.split(":");
  const name = rest.join(":");
  if (!name) return resolvedBy;
  if (channel === "slack") return `Slack user ${name}`;
  if (channel === "dashboard") return `${name} (dashboard)`;
  return name;
}
