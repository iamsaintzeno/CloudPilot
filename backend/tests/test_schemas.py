import pytest
from pydantic import ValidationError

from backend.schemas import (
    Incident,
    IncidentReport,
    InvestigateRequest,
    Probe,
    ProposalDecisionRequest,
    ServiceList,
    ServiceStatus,
)


OBSERVED_AT = "2026-12-27T15:00:00Z"


def incident_payload():
    return {
        "id": "inc-1",
        "service_id": "demo-api",
        "state": "detected",
        "created_at": OBSERVED_AT,
        "updated_at": OBSERVED_AT,
        "evidence": [
            {
                "id": "ev-1",
                "kind": "probe",
                "service_id": "demo-api",
                "message": "Connection refused",
                "observed_at": OBSERVED_AT,
            }
        ],
    }


def test_service_list_before_first_probe():
    response = ServiceList(items=[ServiceStatus(id="demo-api")])
    assert response.model_dump(mode="json") == {
        "items": [
            {
                "id": "demo-api",
                "healthy": None,
                "status_code": None,
                "latency_ms": None,
                "observed_at": None,
                "error_kind": None,
                "consecutive_failures": 0,
            }
        ]
    }


def test_report_serializes_v1_payload_and_nullable_fields():
    incident = incident_payload()
    audit = {
        "id": "audit-1",
        "event_type": "detected",
        "occurred_at": OBSERVED_AT,
        "detail": "Monitor detected failure",
    }
    report = IncidentReport.model_validate({"incident": incident, "audit": [audit]})
    assert report.model_dump(mode="json") == {
        "incident": {
            **incident,
            "diagnosis": None,
            "proposal": None,
            "verification": None,
        },
        "audit": [audit],
    }


def test_awaiting_approval_payload_preserves_action_and_source():
    incident = incident_payload()
    incident.update(
        state="awaiting_approval",
        diagnosis={
            "suspected_cause": "Demo API exited",
            "evidence_ids": ["ev-1"],
            "certainty": "supported",
            "recommended_action": "restart_demo_api",
            "source": "stub",
            "summary": "Demo API is unreachable",
        },
        proposal={
            "id": "prop-1",
            "action": "restart_demo_api",
            "target": "demo-api",
            "expires_at": "2026-12-27T15:02:00Z",
        },
        verification=None,
    )
    model = Incident.model_validate(incident)
    assert model.model_dump(mode="json") == incident
    incident["proposal"]["target"] = "demo-dependency"
    with pytest.raises(ValidationError, match="proposal.target"):
        Incident.model_validate(incident)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("observed_at", "2026-12-27T15:00:00"),
        ("observed_at", "2026-12-27T15:00:00+05:30"),
        ("observed_at", "1798383600"),
        ("healthy", "false"),
        ("status_code", 503.5),
        ("latency_ms", -1),
        ("error_kind", "crashed"),
    ],
)
def test_probe_rejects_invalid_values(field, value):
    probe = {
        "service_id": "demo-api",
        "observed_at": OBSERVED_AT,
        "healthy": False,
        "status_code": 503,
        "latency_ms": 12,
        "error_kind": "http_error",
    }
    assert Probe.model_validate(probe).latency_ms == 12
    probe[field] = value
    with pytest.raises(ValidationError, match=field):
        Probe.model_validate(probe)


def test_v1_mutation_bodies():
    assert InvestigateRequest.model_validate({}).model_dump() == {}
    assert ProposalDecisionRequest(proposal_id="prop-1").model_dump() == {"proposal_id": "prop-1"}
    with pytest.raises(ValidationError):
        InvestigateRequest.model_validate({"proposal_id": "prop-1"})
    with pytest.raises(ValidationError):
        ProposalDecisionRequest.model_validate({"proposal_id": "prop-1", "target": "demo-api"})


@pytest.mark.parametrize(
    ("entry_count", "message", "repeat_id", "error"),
    [
        (21, "probe", False, "evidence"),
        (1, "x" * 501, False, "message"),
        (20, "é" * 500, False, "12 KB"),
        (2, "probe", True, "unique"),
    ],
)
def test_incident_evidence_limits(entry_count, message, repeat_id, error):
    payload = incident_payload()
    evidence_item = payload["evidence"][0]
    payload["evidence"] = [
        {**evidence_item, "id": "ev-0" if repeat_id else f"ev-{index}", "message": message}
        for index in range(entry_count)
    ]
    with pytest.raises(ValidationError, match=error):
        Incident.model_validate(payload)
