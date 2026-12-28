"""Pydantic models for the v1 API and shared monitoring data."""

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
)


ServiceId = Literal["demo-api", "demo-dependency"]
ProbeError = Literal["timeout", "connection_error", "http_error", "slow"]
RuntimeState = Literal["running", "exited", "unknown"]
EvidenceKind = Literal["probe", "runtime", "log", "dependency"]
IncidentState = Literal[
    "detected",
    "investigating",
    "awaiting_approval",
    "needs_review",
    "approved",
    "recovering",
    "verifying",
    "recovered",
    "failed",
]
DiagnosisSource = Literal["adaption", "hosted", "ollama", "stub", "fallback"]
Identifier = Annotated[str, Field(min_length=1)]
Latency = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Count = Annotated[int, Field(strict=True, ge=0)]


def _require_timestamp(value: object) -> str | datetime:
    if isinstance(value, str) and "T" in value:
        return value
    if isinstance(value, datetime):
        return value
    raise ValueError("Expected an ISO-8601 UTC timestamp")


def _require_utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("Timestamp must be in UTC")
    return value


UtcTimestamp = Annotated[
    AwareDatetime, BeforeValidator(_require_timestamp), AfterValidator(_require_utc)
]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Probe(ContractModel):
    service_id: ServiceId
    observed_at: UtcTimestamp
    healthy: StrictBool
    status_code: StrictInt | None
    latency_ms: Latency | None
    error_kind: ProbeError | None


class RuntimeObservation(ContractModel):
    service_id: Literal["demo-api"]
    state: RuntimeState
    observed_at: UtcTimestamp
    logs: list[str]


class ServiceStatus(ContractModel):
    id: ServiceId
    healthy: StrictBool | None = None
    status_code: StrictInt | None = None
    latency_ms: Latency | None = None
    observed_at: UtcTimestamp | None = None
    error_kind: ProbeError | None = None
    consecutive_failures: Count = 0


class EvidenceItem(ContractModel):
    id: Identifier
    kind: EvidenceKind
    service_id: ServiceId
    message: Annotated[str, Field(max_length=500)]
    observed_at: UtcTimestamp


def _validate_evidence(items: list[EvidenceItem]) -> list[EvidenceItem]:
    if len({item.id for item in items}) != len(items):
        raise ValueError("Evidence IDs must be unique within the snapshot")
    encoded_size = sum(len(item.model_dump_json().encode("utf-8")) for item in items)
    array_overhead = 2 + max(0, len(items) - 1)
    if encoded_size + array_overhead > 12_000:
        raise ValueError("Evidence snapshot must fit in 12 KB of JSON")
    return items


EvidenceSnapshot = Annotated[
    list[EvidenceItem], Field(max_length=20), AfterValidator(_validate_evidence)
]


class Diagnosis(ContractModel):
    suspected_cause: str
    evidence_ids: list[Identifier]
    certainty: Literal["supported", "uncertain", "unknown"]
    recommended_action: Literal["restart_demo_api", "none"]
    source: DiagnosisSource
    summary: str


class Proposal(ContractModel):
    id: Identifier
    action: Literal["restart_demo_api"]
    target: Literal["demo-api"]
    expires_at: UtcTimestamp


class Verification(ContractModel):
    healthy: StrictBool
    checks: Count
    checked_at: UtcTimestamp
    detail: str


class Incident(ContractModel):
    id: Identifier
    service_id: ServiceId
    state: IncidentState
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    evidence: EvidenceSnapshot
    diagnosis: Diagnosis | None = None
    proposal: Proposal | None = None
    verification: Verification | None = None


class AuditEvent(ContractModel):
    id: Identifier
    event_type: str
    occurred_at: UtcTimestamp
    detail: str


class HealthResponse(ContractModel):
    status: Literal["healthy"]


class ServiceList(ContractModel):
    items: list[ServiceStatus]


class IncidentList(ContractModel):
    items: Annotated[list[Incident], Field(max_length=50)]


class IncidentReport(ContractModel):
    incident: Incident
    audit: list[AuditEvent]


class InvestigateRequest(ContractModel):
    pass


class ProposalDecisionRequest(ContractModel):
    proposal_id: Identifier
