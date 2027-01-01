import type {
  Incident,
  IncidentListResponse,
  IncidentReportResponse,
  ServiceListResponse,
} from "./types";

export const FIXTURE_MODE_LABEL = "Fixture data — synthetic examples";

export const healthyServicesFixture = {
  items: [
    {
      id: "demo-api",
      healthy: true,
      status_code: 200,
      latency_ms: 42,
      observed_at: "2026-12-27T15:00:00Z",
      error_kind: null,
      consecutive_failures: 0,
    },
    {
      id: "demo-dependency",
      healthy: true,
      status_code: 200,
      latency_ms: 18,
      observed_at: "2026-12-27T15:00:00Z",
      error_kind: null,
      consecutive_failures: 0,
    },
  ],
} satisfies ServiceListResponse;

export const unobservedServiceFixture = {
  items: [
    {
      id: "demo-api",
      healthy: null,
      status_code: null,
      latency_ms: null,
      observed_at: null,
      error_kind: null,
      consecutive_failures: 0,
    },
  ],
} satisfies ServiceListResponse;

export const emptyIncidentsFixture = {
  items: [],
} satisfies IncidentListResponse;

export const detectedCrashIncidentFixture = {
  id: "fixture-inc-detected",
  service_id: "demo-api",
  state: "detected",
  created_at: "2026-12-27T15:00:00Z",
  updated_at: "2026-12-27T15:00:00Z",
  evidence: [
    {
      id: "fixture-ev-probe",
      kind: "probe",
      service_id: "demo-api",
      message: "Connection refused",
      observed_at: "2026-12-27T15:00:00Z",
    },
    {
      id: "fixture-ev-runtime",
      kind: "runtime",
      service_id: "demo-api",
      message: "Container exited",
      observed_at: "2026-12-27T15:00:01Z",
    },
  ],
  diagnosis: null,
  proposal: null,
  verification: null,
} satisfies Incident;

export const awaitingApprovalIncidentFixture = {
  id: "fixture-inc-awaiting-approval",
  service_id: "demo-api",
  state: "awaiting_approval",
  created_at: "2026-12-27T15:00:00Z",
  updated_at: "2026-12-27T15:00:20Z",
  evidence: [
    {
      id: "fixture-ev-probe-approved",
      kind: "probe",
      service_id: "demo-api",
      message: "Connection refused",
      observed_at: "2026-12-27T15:00:00Z",
    },
    {
      id: "fixture-ev-runtime-approved",
      kind: "runtime",
      service_id: "demo-api",
      message: "Container exited",
      observed_at: "2026-12-27T15:00:01Z",
    },
  ],
  diagnosis: {
    suspected_cause: "Demo API process stopped",
    evidence_ids: ["fixture-ev-probe-approved", "fixture-ev-runtime-approved"],
    certainty: "supported",
    recommended_action: "restart_demo_api",
    source: "stub",
    summary: "API unavailable and container exited.",
  },
  proposal: {
    id: "fixture-prop-restart",
    action: "restart_demo_api",
    target: "demo-api",
    expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
  },
  verification: null,
} satisfies Incident;

export const fallbackNeedsReviewIncidentFixture = {
  id: "fixture-inc-needs-review",
  service_id: "demo-api",
  state: "needs_review",
  created_at: "2026-12-27T15:00:00Z",
  updated_at: "2026-12-27T15:00:45Z",
  evidence: [
    {
      id: "fixture-ev-probe-unknown",
      kind: "probe",
      service_id: "demo-api",
      message: "Probe timed out",
      observed_at: "2026-12-27T15:00:00Z",
    },
  ],
  diagnosis: {
    suspected_cause: "Unknown",
    evidence_ids: ["fixture-ev-probe-unknown"],
    certainty: "unknown",
    recommended_action: "none",
    source: "fallback",
    summary: "Diagnosis could not be validated.",
  },
  proposal: null,
  verification: null,
} satisfies Incident;

export const recoveredIncidentReportFixture = {
  incident: {
    id: "fixture-inc-recovered",
    service_id: "demo-api",
    state: "recovered",
    created_at: "2026-12-27T15:00:00Z",
    updated_at: "2026-12-27T15:02:20Z",
    evidence: [
      {
        id: "fixture-ev-recovered-probe",
        kind: "probe",
        service_id: "demo-api",
        message: "Connection refused before recovery",
        observed_at: "2026-12-27T15:00:00Z",
      },
      {
        id: "fixture-ev-recovered-runtime",
        kind: "runtime",
        service_id: "demo-api",
        message: "Container exited before recovery",
        observed_at: "2026-12-27T15:00:01Z",
      },
    ],
    diagnosis: {
      suspected_cause: "Demo API process stopped",
      evidence_ids: ["fixture-ev-recovered-probe", "fixture-ev-recovered-runtime"],
      certainty: "supported",
      recommended_action: "restart_demo_api",
      source: "stub",
      summary: "API unavailable and container exited.",
    },
    proposal: {
      id: "fixture-prop-recovered",
      action: "restart_demo_api",
      target: "demo-api",
      expires_at: "2026-12-27T15:02:20Z",
    },
    verification: {
      healthy: true,
      checks: 3,
      checked_at: "2026-12-27T15:02:20Z",
      detail: "Three consecutive healthy probes",
    },
  },
  audit: [
    {
      id: "fixture-audit-approved",
      event_type: "approved",
      occurred_at: "2026-12-27T15:00:20Z",
      detail: "Human approval received",
    },
  ],
} satisfies IncidentReportResponse;

export const incidentListFixture = {
  items: [
    awaitingApprovalIncidentFixture,
    detectedCrashIncidentFixture,
    fallbackNeedsReviewIncidentFixture,
  ],
} satisfies IncidentListResponse;
