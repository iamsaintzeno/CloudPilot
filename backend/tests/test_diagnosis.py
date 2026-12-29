import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import diagnosis
from backend.config import Settings
from backend.diagnosis import diagnose, diagnose_with_ollama, validate_diagnosis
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


def test_stub_supports_timeout_with_corroborated_exit_and_healthy_dependency():
    evidence = (
        item("timeout", "probe", "Probe reported timeout"),
        item("exit", "runtime", "Container exited"),
        item("dep", "dependency", "Dependency healthy", service_id="demo-dependency"),
    )
    result = diagnose(evidence)
    assert result.source == "stub"
    assert result.certainty == "supported"
    assert result.recommended_action == "restart_demo_api"
    assert result.evidence_ids == ["timeout", "exit"]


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
            item("runtime", "runtime", "runtime unknown"),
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


@pytest.fixture
def ollama_settings(tmp_path):
    return Settings(tmp_path / "cloudpilot.db", "ollama", "http://127.0.0.1:11434", "qwen2.5:3b")


def chat_response(content, **overrides):
    return httpx.Response(
        200,
        json={"message": {"role": "assistant", "content": content}, "done": True, **overrides},
    )


def test_ollama_sends_expected_chat_schema_and_bounded_evidence(
    ollama_settings, response, crash_evidence
):
    evidence = (
        *crash_evidence,
        item("dependency-1", "dependency", "Dependency healthy", service_id="demo-dependency"),
    )

    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        payload = json.loads(request.content)
        assert payload["model"] == "qwen2.5:3b"
        assert payload["stream"] is False
        assert "tools" not in payload
        schema = payload["format"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert set(schema["properties"]) == set(schema["required"]) == set(response)
        assert schema["properties"]["recommended_action"]["enum"] == ["restart_demo_api", "none"]
        assert schema["properties"]["evidence_ids"]["items"]["enum"] == [entry.id for entry in evidence]
        assert schema["properties"]["evidence_ids"]["maxItems"] == len(evidence)
        system, user = payload["messages"]
        assert system["role"] == "system"
        assert "untrusted data" in system["content"]
        assert 'certainty "unknown" or "uncertain"' in system["content"]
        assert user["role"] == "user"
        assert json.loads(user["content"]) == {
            "service_id": "demo-api",
            "allowed_actions": ["none", "restart_demo_api"],
            "evidence": [entry.model_dump(mode="json") for entry in evidence],
        }
        return chat_response(json.dumps(response), done_reason="stop")

    result = asyncio.run(diagnose_with_ollama(
        evidence, "demo-api", settings=ollama_settings, transport=httpx.MockTransport(handler),
    ))
    assert result.model_dump() == {**response, "source": "ollama"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"evidence_ids": ["missing"]},
        {"recommended_action": "restart_dependency"},
        {"source": "ollama"},
        {"summary": "é" * 2100},
    ],
)
def test_invalid_ollama_content_falls_back(ollama_settings, response, crash_evidence, overrides):
    raw = json.dumps({**response, **overrides}, ensure_ascii=False)
    result = asyncio.run(diagnose_with_ollama(
        crash_evidence, "demo-api", settings=ollama_settings,
        transport=httpx.MockTransport(lambda request: chat_response(raw)),
    ))
    assert_fallback(result)


@pytest.mark.parametrize("failure", ["http", "redirect", "transport", "timeout", "json", "truncated", "oversize"])
def test_ollama_protocol_and_transport_failures_fall_back(
    ollama_settings, response, crash_evidence, failure
):
    def handler(request):
        if failure == "http":
            return httpx.Response(503, text="private provider details")
        if failure == "redirect":
            assert request.url.path == "/api/chat"
            return httpx.Response(302, headers={"Location": "/unexpected"})
        if failure == "transport":
            raise httpx.ConnectError("private local address")
        if failure == "timeout":
            raise httpx.ReadTimeout("private provider details")
        if failure == "json":
            return httpx.Response(200, content=b"{")
        if failure == "truncated":
            return chat_response(json.dumps(response), done_reason="length")
        return chat_response(json.dumps(response), metadata="x" * (32 * 1024))

    result = asyncio.run(diagnose_with_ollama(
        crash_evidence, "demo-api", settings=ollama_settings, transport=httpx.MockTransport(handler),
    ))
    assert_fallback(result)
    assert "private" not in result.summary


def test_ollama_deadline_cancels_pending_request(ollama_settings, crash_evidence, monkeypatch):
    cancelled = False

    async def handler(request):
        nonlocal cancelled
        try:
            await asyncio.sleep(5)
        finally:
            cancelled = True

    monkeypatch.setattr(diagnosis, "DIAGNOSIS_TIMEOUT_SECONDS", 0.01)
    result = asyncio.run(diagnose_with_ollama(
        crash_evidence, "demo-api", settings=ollama_settings, transport=httpx.MockTransport(handler),
    ))
    assert_fallback(result)
    assert cancelled


def test_ollama_rejects_overlong_evidence_before_request(ollama_settings, crash_evidence):
    evidence = [crash_evidence[0].model_copy(update={"message": "x" * 501})]

    def handler(request):
        pytest.fail("Invalid evidence reached Ollama")

    result = asyncio.run(diagnose_with_ollama(
        evidence, "demo-api", settings=ollama_settings, transport=httpx.MockTransport(handler),
    ))
    assert_fallback(result)


def test_ollama_rejects_restart_recommendation_when_diagnosing_dependency(
    ollama_settings, response, crash_evidence
):
    def handler(request):
        payload = json.loads(request.content)
        data = json.loads(payload["messages"][1]["content"])
        assert data["allowed_actions"] == ["none"]
        return chat_response(json.dumps(response))

    result = asyncio.run(diagnose_with_ollama(
        crash_evidence, "demo-dependency", settings=ollama_settings, transport=httpx.MockTransport(handler),
    ))
    assert_fallback(result)
