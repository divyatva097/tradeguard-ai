// Shapes of the backend's JSON. Kept in one file so a schema change is one diff.

export type Route = "auto" | "escalate";
export type CaseStatus = "auto_resolved" | "pending_review" | "human_resolved" | "expired";
export type Severity = "low" | "medium" | "high" | "critical";
export type Decision = "approve" | "freeze" | "dismiss";

export interface Reason {
  code: string;
  text: string;
}

export interface CaseSummary {
  id: string;
  alert_type: string;
  variant: string | null;
  account_id: string;
  severity: Severity;
  risk_score: number;
  confidence: number;
  exposure_usd: number;
  status: CaseStatus;
  route: Route;
  action: string | null;
  recommended_action: string;
  interim_action: string | null;
  summary: string;
  rationale: string;
  escalation_reasons: Reason[];
  learned: string | null;
  assessment_source: string;
  detected_at: string;
  decided_at: string;
  triage_ms: number;
  resolved_at: string | null;
  resolved_by: string | null;
  human_decision: string | null;
  note: string | null;
  slack_channel: string | null;
  slack_ts: string | null;
}

export interface TraceStep {
  step: string;
  title: string;
  at: string;
  duration_ms: number;
  summary: string;
  data: Record<string, unknown>;
}

export interface Factor {
  label: string;
  delta: number;
}

export interface Rule {
  id: string;
  source: string;
  title: string;
}

export interface Precedent {
  id: number;
  similarity: number;
  human_decision: string;
  decided_by: string;
  summary: string;
  exposure_usd: number;
  created_at: string;
}

export interface AuditEntry {
  id: number;
  ts: string;
  case_id: string | null;
  account_id: string | null;
  actor: string;
  event: string;
  detail: Record<string, unknown>;
  prev_hash: string | null;
  hash: string;
}

export interface AccountView {
  id?: string;
  name?: string;
  tier?: string;
  kyc_level?: number;
  home_country?: string;
  status?: string;
}

export interface LlmMeta {
  used: boolean;
  reason?: string;
  provider?: string;
  model?: string;
  latency_ms?: number;
}

export interface CaseDetail extends CaseSummary {
  evidence: Record<string, unknown>;
  context: { account?: AccountView; history?: Record<string, number> } | null;
  rules: Rule[];
  precedents: Precedent[];
  factors: Factor[];
  trace: TraceStep[];
  llm: LlmMeta | null;
  audit: AuditEntry[];
  trader_message?: string;
}

export interface Tick {
  symbol: string;
  price: number;
  qty: number;
  side: "buy" | "sell";
  ts: number;
  source: string;
}

export interface ActivityEvent {
  id: string;
  ts: number;
  kind: string;
  account_id: string;
  symbol?: string;
  side?: string;
  price?: number;
  qty?: number;
  notional?: number;
  leverage?: number;
  counterparty_id?: string;
  country?: string;
  device_id?: string;
  amount?: number;
  requests?: number;
  endpoint?: string;
  destination_new?: boolean;
}

export interface FeedStatus {
  source: string;
  connected: boolean;
  live: boolean;
}

export interface TypeBreakdown {
  alert_type: string;
  total: number;
  auto: number;
  escalated: number;
}

export interface TimelineBucket {
  t: string;
  auto: number;
  escalated: number;
}

export interface Stats {
  total: number;
  auto_resolved: number;
  pending_review: number;
  human_resolved: number;
  expired: number;
  learned_auto: number;
  llm_assessed: number;
  auto_rate: number;
  triage_ms: { p50: number; p95: number; avg: number };
  human_response_s: { avg: number; count: number };
  by_type: TypeBreakdown[];
  timeline: TimelineBucket[];
  memory_count: number;
}

export interface SystemInfo {
  version: string;
  role: string;
  store: string;
  bus: string;
  slack: boolean;
  slack_interactive: boolean;
  dashboard_review: boolean;
  llm: { enabled: boolean; provider: string | null; model: string | null; mode: string };
  policy: { exposure_escalation_usd: number; confidence_floor: number };
  uptime_s: number;
}

export interface ChaosEvent {
  scenario: string;
  label: string;
  ts: number;
}

export type PricePoint = [number, number];

export interface Snapshot {
  activity: ActivityEvent[];
  market: Tick[];
  prices: Record<string, number>;
  price_history: Record<string, PricePoint[]>;
  feed: FeedStatus;
  mode: string;
  shock: string[];
  cases: CaseSummary[];
  stats: Stats;
  system: SystemInfo;
  chaos: ChaosEvent | null;
}

export interface MemoryEntry {
  id: number;
  case_id: string;
  alert_type: string;
  variant: string | null;
  account_id: string;
  human_decision: string;
  action_taken: string;
  exposure_usd: number;
  summary: string;
  note: string | null;
  decided_by: string;
  created_at: string;
}

export interface Page<T> {
  total: number;
  items: T[];
}

export interface ChainVerdict {
  checked: number;
  valid: boolean;
  broken_at: number | null;
  first_id: number | null;
  last_id: number | null;
}

export type ServerMessage =
  | ({ type: "snapshot" } & Snapshot)
  | {
      type: "batch";
      ts: number;
      activity: ActivityEvent[];
      market: Tick[];
      prices: Record<string, number>;
      feed: FeedStatus;
      mode: string;
      shock: string[];
    }
  | { type: "case"; case: CaseSummary }
  | { type: "stats"; stats: Stats; system: SystemInfo }
  | ({ type: "chaos" } & ChaosEvent);
