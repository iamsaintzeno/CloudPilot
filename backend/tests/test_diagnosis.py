import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.diagnosis import diagnose, validate_diagnosis
from backend.schemas import EvidenceItem


NOW = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)


def item(identifier, kind, message, *, service_id="demo-api", seconds=0):
    return EvidenceItem(
        id=identifier, kind=kind, service_id=service_id, message=message,
        observed_at=NOW + timedelta(seconds=seconds),
    )


@pytest.fixture
def crash_evidence():
    return (
        item("probe-1", "probe", "Connection refused"),
        item("runtime-1", "runtime", "Container exited"),
    )


@pytest.fixture
def response():
    return {
        "suspected_cause": "Demo API process stopped",
        "evidence_ids": ["probe-1", "runtime-1"],
        "certainty": "supported",
        "recommended_action": "restart_demo_api",
        "summary": "The probe failed and the container exited.",
    }


def assert_fallback(result):
    assert result.source == "fallback"
    assert result.certainty == "unknown"
    assert result.recommended_action == "none"
    assert result.evidence_ids == []


def test_stub_is_deterministic_and_uses_only_snapshot_ids(crash_evidence):
    result = diagnose(crash_evidence)
    assert result == diagnose(crash_evidence)
    assert result.source == "stub"
    assert result.certainty == "supported"
    assert result.recommended_action == "restart_demo_api"
    assert result.evidence_ids == ["probe-1", "runtime-1"]
    assert result.summary.startswith("Stub:")


def test_validator_assigns_source_from_adapter_metadata(response, crash_evidence):
    result = validate_diagnosis(json.dumps(response).encode("utf-8"), crash_evidence, source="stub")
    assert result.model_dump() == {**response, "source": "stub"}


@pytest.mark.parametrize(
    "raw",
    ["{", "null", "[]", "42", "{} trailing text", b'{"summary":"\xff"}', "[" * 1500 + "]" * 1500],
)
def test_malformed_responses_fall_back(raw, crash_evidence):
    assert_fallback(validate_diagnosis(raw, crash_evidence, source="stub"))


def test_duplicate_json_key_in_otherwise_valid_response_falls_back(response, crash_evidence):
    raw = json.dumps(response)[:-1] + ', "certainty": "unknown"}'
    assert_fallback(validate_diagnosis(raw, crash_evidence, source="stub"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": "hosted"},
        {"extra": "arbitrary content"},
        {"evidence_ids": ["probe-1", "fabricated"]},
        {"evidence_ids": ["probe-1", "probe-1"]},
        {"evidence_ids": [1]},
        {"evidence_ids": "probe-1"},
        {"evidence_ids": []},
        {"recommended_action": "restart_dependency"},
        {"recommended_action": "docker compose restart demo-api"},
        {"summary": None},
        {"summary": "\ud800"},
        {"certainty": "very sure"},
        {"certainty": "unknown"},
        {"certainty": "uncertain"},
    ],
)
def test_invalid_or_contradictory_fields_fall_back(response, crash_evidence, overrides):
    raw = json.dumps({**response, **overrides})
    result = validate_diagnosis(raw, crash_evidence, source="stub")
    assert_fallback(result)
    assert "arbitrary content" not in result.summary


def test_missing_field_and_oversized_output_fall_back(response, crash_evidence):
    oversized = json.dumps({**response, "summary": "é" * 2100}, ensure_ascii=False)
    assert_fallback(validate_diagnosis(oversized, crash_evidence, source="stub"))
    response.pop("summary")
    assert_fallback(validate_diagnosis(json.dumps(response), crash_evidence, source="stub"))


@pytest.mark.parametrize(
    "evidence",
    [
        (),
        (item("timeout", "probe", "Probe reported timeout"),),
        (item("probe", "probe", "Connection refused"),),
        (item("probe", "probe", "Connection refused"), item("log", "log", "Container exited")),
        (
            item("timeout", "probe", "Probe reported timeout"),
            item("exit", "runtime", "Container exited"),
        ),
        (
            item("probe", "probe", "Connection refused"),
            item("exit", "runtime", "Container exited"),
            item("running", "runtime", "Container running", seconds=1),
        ),
        (
            item("probe", "probe", "Connection refused"),
            item("exit", "runtime", "Container exited"),
            item("running", "runtime", "Container running"),
        ),
        (
            item("probe", "probe", "Connection refused"),
            item("exit", "runtime", "Container exited"),
            item("dep", "dependency", "Dependency unreachable", service_id="demo-dependency"),
        ),
    ],
)
def test_stub_abstains_when_evidence_is_missing_or_ambiguous(evidence):
    result = diagnose(evidence)
    assert result.source == "stub"
    assert result.certainty == "unknown"
    assert result.recommended_action == "none"
    assert result.evidence_ids == []


def test_invalid_evidence_snapshot_falls_back(crash_evidence):
    assert_fallback(diagnose((*crash_evidence, crash_evidence[0])))
