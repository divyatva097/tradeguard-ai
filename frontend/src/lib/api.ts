import type {
  AuditEntry,
  CaseDetail,
  CaseSummary,
  ChainVerdict,
  Decision,
  MemoryEntry,
  Page,
  Snapshot,
} from "./types";

const configured = (import.meta.env.VITE_API_URL as string | undefined) ?? "http://localhost:8000";

export const API_URL = configured.replace(/\/+$/, "");
export const WS_URL = `${API_URL.replace(/^http/, "ws")}/ws`;

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const init: RequestInit =
    body === undefined
      ? { method: "GET" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, init);
  } catch {
    throw new ApiError(0, `Cannot reach the backend at ${API_URL}. Is it running?`);
  }
  if (!response.ok) {
    let message = `The backend answered ${response.status}`;
    try {
      const payload = (await response.json()) as { message?: string; detail?: unknown };
      if (payload.message) message = payload.message;
      else if (typeof payload.detail === "string") message = payload.detail;
    } catch {
      // keep the generic message
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

/** Fill in every list a case file renders, so a partial payload can never crash the view. */
function normaliseCase(detail: CaseDetail): CaseDetail {
  return {
    ...detail,
    escalation_reasons: detail.escalation_reasons ?? [],
    evidence: detail.evidence ?? {},
    rules: detail.rules ?? [],
    precedents: detail.precedents ?? [],
    factors: detail.factors ?? [],
    trace: detail.trace ?? [],
    audit: detail.audit ?? [],
  };
}

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  snapshot: () => request<Snapshot>("/api/snapshot"),
  cases: (params: { status?: string; alert_type?: string; q?: string; limit?: number; offset?: number }) =>
    request<Page<CaseSummary>>(`/api/cases${query(params)}`),
  caseDetail: (id: string) => request<CaseDetail>(`/api/cases/${encodeURIComponent(id)}`).then(normaliseCase),
  review: (id: string, decision: Decision, reviewer: string, note: string) =>
    request<CaseDetail>(`/api/cases/${encodeURIComponent(id)}/review`, { decision, reviewer, note }).then(
      normaliseCase,
    ),
  audit: (params: { q?: string; case_id?: string; limit?: number; offset?: number }) =>
    request<Page<AuditEntry>>(`/api/audit${query(params)}`),
  verifyAudit: () => request<ChainVerdict>("/api/audit/verify?limit=2000"),
  memory: () => request<{ items: MemoryEntry[] }>("/api/memory?limit=100"),
  chaos: (scenario: string) => request<{ ok: boolean; label: string }>("/api/chaos", { scenario }),
};
