export type IncidentState =
  | "detected"
  | "investigating"
  | "awaiting_approval"
  | "needs_review"
  | "approved"
  | "recovering"
  | "verifying"
  | "recovered"
  | "failed";

export type EvidenceKind = "probe" | "runtime" | "log" | "dependency";

export type DiagnosisCertainty = "supported" | "uncertain" | "unknown";

export type DiagnosisSource =
  | "adaption"
  | "hosted"
  | "ollama"
  | "stub"
  | "fallback";

export type RecommendedAction = "restart_demo_api" | "none";

export type ProposalAction = "restart_demo_api";

export type ErrorKind =
  | "timeout"
  | "connection_error"
  | "http_error"
  | "slow";

export interface HealthResponse {
  status: "healthy";
}

export interface ServiceStatus {
  id: string;
  healthy: boolean | null;
  status_code: number | null;
  latency_ms: number | null;
  observed_at: string | null;
  error_kind: ErrorKind | null;
  consecutive_failures: number;
}

export interface EvidenceItem {
  id: string;
  kind: EvidenceKind;
  service_id: string;
  message: string;
  observed_at: string;
}

export interface Diagnosis {
  suspected_cause: string;
  evidence_ids: string[];
  certainty: DiagnosisCertainty;
  recommended_action: RecommendedAction;
  source: DiagnosisSource;
  summary: string;
}

export interface Proposal {
  id: string;
  action: ProposalAction;
  target: "demo-api";
  expires_at: string;
}

export interface Verification {
  healthy: boolean;
  checks: number;
  checked_at: string;
  detail: string;
}

export interface Incident {
  id: string;
  service_id: string;
  state: IncidentState;
  created_at: string;
  updated_at: string;
  evidence: EvidenceItem[];
  diagnosis: Diagnosis | null;
  proposal: Proposal | null;
  verification: Verification | null;
}

export interface AuditEvent {
  id: string;
  event_type: string;
  occurred_at: string;
  detail: string;
}

export interface ServiceListResponse {
  items: ServiceStatus[];
}

export interface IncidentListResponse {
  items: Incident[];
}

export interface IncidentReportResponse {
  incident: Incident;
  audit: AuditEvent[];
}

export interface ProposalDecisionRequest {
  proposal_id: string;
}

export interface ApiErrorResponse {
  detail: string | unknown[];
}
