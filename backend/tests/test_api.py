import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import db
from backend import main
from backend.diagnosis import diagnose_with_ollama
from backend.main import app, get_diagnosis_function
from backend.schemas import Diagnosis, EvidenceItem, Probe, RuntimeObservation


NOW = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "api.db"
    monkeypatch.setenv("CLOUDPILOT_DB", str(path))
    monkeypatch.setenv("DIAG_PROVIDER", "stub")
    return path


@pytest.fixture
def client(db_path):
    with TestClient(app) as test_client:
        yield test_client


def detect_incident(path, service_id="demo-api", *, evidence=(), at=NOW):
    for seconds in (-4, -2, 0):
        incident = db.record_probe(
            path,
            Probe(
                service_id=service_id,
                observed_at=at + timedelta(seconds=seconds),
                status_code=None,
                latency_ms=None,
                healthy=False,
                error_kind="connection_error",
            ),
            evidence=evidence,
        )
    assert incident is not None
    return incident


def test_health_and_empty_database_contract(client):
    assert client.get("/health").json() == {"status": "healthy"}
    assert client.get("/api/v1/health").status_code == 404
    assert client.get("/api/v1/incidents").json() == {"items": []}
    response = client.get("/api/v1/services")
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "id": service_id,
                "healthy": None,
                "status_code": None,
                "latency_ms": None,
                "observed_at": None,
                "error_kind": None,
                "consecutive_failures": 0,
            }
            for service_id in ("demo-api", "demo-dependency")
        ]
    }


def test_detected_incident_round_trips_through_all_read_models(client, db_path):
    incident = detect_incident(db_path)
    expected = incident.model_dump(mode="json")
    detail = client.get(f"/api/v1/incidents/{incident.id}")
    assert detail.status_code == 200
    assert detail.json() == expected
    assert detail.json()["diagnosis"] is None
    assert detail.json()["proposal"] is None
    assert detail.json()["verification"] is None

    listing = client.get("/api/v1/incidents")
    assert listing.status_code == 200
    assert listing.json() == {"items": [expected]}
    report = client.get(f"/api/v1/incidents/{incident.id}/report")
    assert report.status_code == 200
    assert report.json()["incident"] == expected
    event, = report.json()["audit"]
    assert set(event) == {"id", "event_type", "occurred_at", "detail"}
    assert event["event_type"] == "detected"
    assert event["occurred_at"] == "2026-12-28T09:00:00Z"
    assert event["detail"] == "Monitor observed three consecutive failed or slow probes"
    assert client.get("/api/v1/services").json()["items"][0] == {
        "id": "demo-api",
        "healthy": False,
        "status_code": None,
        "latency_ms": None,
        "observed_at": "2026-12-28T09:00:00Z",
        "error_kind": "connection_error",
        "consecutive_failures": 3,
    }


def test_incident_list_orders_by_creation_and_limits_to_newest_50(client, db_path):
    rows = [
        (f"incident-{minute}", f"2026-12-28T08:{minute:02}:00Z", "2026-12-28T10:00:00Z")
        for minute in reversed(range(51))
    ]
    rows += [
        ("whole-second", "2026-12-28T09:00:00Z", "2026-12-28T10:00:00Z"),
        ("fractional-second", "2026-12-28T09:00:00.000001Z", "2026-12-28T09:00:00.000001Z"),
    ]
    with closing(db.connect(db_path)) as connection, connection:
        connection.executemany(
            """
            INSERT INTO incidents (id, service_id, state, created_at, updated_at, evidence_json)
            VALUES (?, 'demo-api', 'needs_review', ?, ?, '[]')
            """,
            rows,
        )
    response = client.get("/api/v1/incidents")
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [
        "fractional-second", "whole-second",
        *(f"incident-{minute}" for minute in reversed(range(3, 51))),
    ]
    assert client.get("/api/v1/incidents/incident-0").status_code == 200


@pytest.mark.parametrize("suffix", ["", "/report"])
def test_unknown_incident_is_a_fastapi_404(client, suffix):
    response = client.get(f"/api/v1/incidents/unknown{suffix}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Incident not found"}


def test_database_errors_are_503_without_underlying_details(client, monkeypatch):
    def unavailable(path):
        raise sqlite3.OperationalError("private path in SQLite diagnostic")

    monkeypatch.setattr(db, "connect", unavailable)
    origin = "http://127.0.0.1:5173"
    for route in ("/services", "/incidents", "/incidents/unknown", "/incidents/unknown/report"):
        response = client.get(f"/api/v1{route}", headers={"Origin": origin})
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable"}
        assert response.headers["access-control-allow-origin"] == origin
    assert client.get("/health").json() == {"status": "healthy"}


@pytest.mark.parametrize("origin", ["http://127.0.0.1:5173", "http://localhost:5173"])
def test_browser_reads_allow_exact_frontend_origins(client, origin):
    response = client.get("/api/v1/services", headers={"Origin": origin})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "Origin" in response.headers["vary"]

    preflight = client.options(
        "/api/v1/services", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-methods"] == "GET, POST"


@pytest.mark.parametrize(
    "origin",
    ["http://127.0.0.1:5174", "https://localhost:5173", "http://localhost.example:5173", "null"],
)
def test_other_origins_receive_no_cors_permission(client, origin):
    response = client.get("/api/v1/services", headers={"Origin": origin})
    assert "access-control-allow-origin" not in response.headers
    preflight = client.options(
        "/api/v1/services", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers


def test_frozen_routes_and_mutation_request_contracts(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {
        "/health", "/api/v1/services", "/api/v1/incidents",
        "/api/v1/incidents/{id}", "/api/v1/incidents/{id}/report",
        "/api/v1/incidents/{id}/investigate",
        "/api/v1/incidents/{id}/approve", "/api/v1/incidents/{id}/reject",
    }
    operation = paths.pop("/api/v1/incidents/{id}/investigate")["post"]
    assert operation["requestBody"]["required"] is True
    assert operation["requestBody"]["content"]["application/json"]["schema"]["additionalProperties"] is False
    assert set(operation["responses"]) == {"202", "403", "404", "409", "422", "503"}
    for name, success in (("approve", "202"), ("reject", "200")):
        decision = paths.pop(f"/api/v1/incidents/{{id}}/{name}")["post"]
        request = decision["requestBody"]
        assert request["required"] is True
        schema = request["content"]["application/json"]["schema"]
        assert schema["required"] == ["proposal_id"]
        assert schema["additionalProperties"] is False
        assert set(decision["responses"]) == {success, "403", "404", "409", "422", "503"}
    assert all(set(methods) == {"get"} for methods in paths.values())


def test_startup_resolves_an_abandoned_investigation(db_path):
    db.init_db(db_path)
    incident = detect_incident(db_path)
    db.claim_investigation(db_path, incident.id, now=NOW)
    with TestClient(app) as client:
        response = client.get(f"/api/v1/incidents/{incident.id}/report")
        assert response.status_code == 200
        report = response.json()
        assert report["incident"]["state"] == "needs_review"
        assert report["audit"][-1]["event_type"] == "investigation_interrupted"


@pytest.fixture
def inject_diagnosis(monkeypatch):
    def inject(function):
        monkeypatch.setitem(app.dependency_overrides, get_diagnosis_function, lambda: function)
    return inject


def wait_for_report(client, incident_id, *, state="needs_review"):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        response = client.get(f"/api/v1/incidents/{incident_id}/report")
        assert response.status_code == 200
        report = response.json()
        if report["incident"]["state"] == state:
            return report
        sleep(0.01)
    pytest.fail(f"Incident did not reach {state}")


def test_injected_diagnosis_completes_once_and_survives_api_restart(db_path, inject_diagnosis):
    calls = []

    async def diagnose(evidence, service_id):
        assert service_id == "demo-api"
        calls.append(tuple(item.id for item in evidence))
        return Diagnosis(
            suspected_cause="Fixture fault",
            evidence_ids=[evidence[0].id],
            certainty="supported",
            recommended_action="none",
            source="stub",
            summary="Test fixture diagnosis",
        )

    inject_diagnosis(diagnose)
    with TestClient(app) as client:
        incident = detect_incident(db_path)
        path = f"/api/v1/incidents/{incident.id}/investigate"
        response = client.post(path, json={}, headers={"Origin": "http://127.0.0.1:5173"})
        assert response.status_code == 202
        assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
        saved = response.json()
        assert (saved["state"], saved["diagnosis"], saved["proposal"]) == ("investigating", None, None)
        expected_evidence = incident.model_dump(mode="json")["evidence"]
        assert saved["evidence"] == expected_evidence
        report = wait_for_report(client, incident.id)
        assert client.post(path, json={}).status_code == 409
        assert report["incident"]["diagnosis"]["source"] == "stub"
        assert report["incident"]["evidence"] == expected_evidence
        assert report["incident"]["proposal"] is None
        assert [event["event_type"] for event in report["audit"]] == [
            "detected", "investigating", "needs_review",
        ]

    with TestClient(app) as client:
        assert client.get(f"/api/v1/incidents/{incident.id}/report").json() == report
    assert calls == [(incident.evidence[0].id,)]


def test_concurrent_investigations_have_one_claim_and_bounded_capacity(client, db_path, inject_diagnosis):
    first = detect_incident(db_path)
    second = detect_incident(db_path, "demo-dependency")
    start = Barrier(4)
    release = Event()
    calls = []

    async def diagnose(evidence, service_id):
        calls.append(evidence[0].id)
        while not release.is_set():
            await asyncio.sleep(0.01)
        return Diagnosis(
            suspected_cause="Unknown", evidence_ids=[], certainty="unknown",
            recommended_action="none", source="stub", summary="Test fixture abstention",
        )

    inject_diagnosis(diagnose)
    path = f"/api/v1/incidents/{first.id}/investigate"

    def attempt(_):
        start.wait(timeout=5)
        return client.post(path, json={}).status_code

    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            statuses = list(executor.map(attempt, range(4)))
        assert sorted(statuses) == [202, 409, 409, 409]
        assert client.get(f"/api/v1/incidents/{first.id}").json()["state"] == "investigating"
        assert client.post("/api/v1/incidents/missing/investigate", json={}).status_code == 404
        second_path = f"/api/v1/incidents/{second.id}/investigate"
        response = client.post(second_path, json={})
        assert response.status_code == 503
        assert response.json() == {"detail": "Investigation worker busy"}
        assert db.get_incident(db_path, second.id).state == "detected"
    finally:
        release.set()
    wait_for_report(client, first.id)
    deadline = monotonic() + 5
    while monotonic() < deadline:
        response = client.post(second_path, json={})
        if response.status_code != 503:
            break
        sleep(0.01)
    assert response.status_code == 202
    wait_for_report(client, second.id)
    assert calls == [first.evidence[0].id, second.evidence[0].id]


@pytest.mark.parametrize(
    ("headers", "body", "status"),
    [
        ({"Origin": "http://localhost:5174", "Content-Type": "application/json"}, "{", 403),
        ({"Origin": "null", "Content-Type": "application/json"}, "{}", 403),
        ({"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"}, "{}", 403),
        ({"Content-Type": "text/plain"}, "{}", 422),
        ({}, "{}", 422),
        ({"Content-Type": "application/json"}, '{"private-input":"private-value"}', 422),
        ({"Content-Type": "application/json"}, "{", 422),
        ({"Content-Type": "application/json"}, "", 422),
        ({"Content-Type": "application/json"}, "null", 422),
        ({"Content-Type": "application/json"}, "[]", 422),
    ],
)
def test_invalid_investigation_requests_do_not_claim(client, db_path, headers, body, status):
    incident = detect_incident(db_path)
    response = client.post(f"/api/v1/incidents/{incident.id}/investigate", headers=headers, content=body)
    assert response.status_code == status
    assert isinstance(response.json()["detail"], str)
    assert "private" not in response.text
    assert db.get_incident(db_path, incident.id).state == "detected"


def test_investigation_cors_preflight_and_loopback_same_origin(db_path):
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        incident = detect_incident(db_path)
        path = f"/api/v1/incidents/{incident.id}/investigate"
        for origin, status in (("http://localhost:5173", 200), ("http://localhost:5174", 400)):
            response = client.options(path, headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            })
            assert response.status_code == status
            if status == 200:
                assert response.headers["access-control-allow-origin"] == origin
        response = client.post(path, headers={
            "Origin": "http://127.0.0.1:8000", "Content-Type": "application/json; charset=utf-8",
        }, content="{}")
        assert response.status_code == 202
        report = wait_for_report(client, incident.id)
        assert report["incident"]["diagnosis"]["source"] == "stub"
        assert report["incident"]["diagnosis"]["certainty"] == "unknown"


def test_configured_ollama_provider_persists_validated_result(db_path, monkeypatch):
    monkeypatch.setenv("DIAG_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

    def handler(request):
        payload = json.loads(request.content)
        assert payload["model"] == "qwen2.5:3b"
        data = json.loads(payload["messages"][1]["content"])
        assert data["service_id"] == "demo-api"
        result = {
            "suspected_cause": "Unknown", "evidence_ids": [data["evidence"][0]["id"]],
            "certainty": "uncertain", "recommended_action": "none",
            "summary": "A connection failure alone does not establish the cause.",
        }
        return httpx.Response(200, json={
            "done": True, "message": {"role": "assistant", "content": json.dumps(result)},
        })

    async def mocked_ollama(evidence, service_id, *, settings):
        return await diagnose_with_ollama(
            evidence, service_id, settings=settings, transport=httpx.MockTransport(handler),
        )

    monkeypatch.setattr(main, "diagnose_with_ollama", mocked_ollama)
    with TestClient(app) as client:
        incident = detect_incident(db_path)
        assert client.post(f"/api/v1/incidents/{incident.id}/investigate", json={}).status_code == 202
        report = wait_for_report(client, incident.id)
        diagnosis = report["incident"]["diagnosis"]
        assert diagnosis["source"] == "ollama"
        assert diagnosis["certainty"] == "uncertain"
        assert diagnosis["recommended_action"] == "none"
        assert diagnosis["evidence_ids"] == [incident.evidence[0].id]
        assert report["incident"]["proposal"] is None


def test_stub_recommendation_is_saved_without_creating_proposal(client, db_path):
    evidence = (
        EvidenceItem(
            id=str(uuid4()), kind="probe", service_id="demo-api",
            observed_at=NOW, message="Connection refused",
        ),
        EvidenceItem(
            id=str(uuid4()), kind="runtime", service_id="demo-api",
            observed_at=NOW, message="Container exited",
        ),
    )
    incident = detect_incident(db_path, evidence=evidence)
    assert client.post(f"/api/v1/incidents/{incident.id}/investigate", json={}).status_code == 202
    saved = wait_for_report(client, incident.id)["incident"]
    assert saved["diagnosis"]["source"] == "stub"
    assert saved["diagnosis"]["recommended_action"] == "restart_demo_api"
    assert saved["diagnosis"]["evidence_ids"] == [item.id for item in evidence]
    assert saved["proposal"] is None


@pytest.fixture
def pending_proposal(client, db_path, monkeypatch):
    clock = [NOW]
    monkeypatch.setattr(db, "_operation_time", lambda now: clock[0] if now is None else now)
    db.record_probe(db_path, Probe(
        service_id="demo-dependency", observed_at=NOW, healthy=True,
        status_code=200, latency_ms=5, error_kind=None,
    ))
    db.save_runtime_observation(db_path, RuntimeObservation(
        service_id="demo-api", state="exited", observed_at=NOW, logs=[],
    ))
    evidence = (
        EvidenceItem(
            id=str(uuid4()), kind="probe", service_id="demo-api",
            observed_at=NOW, message="Connection refused",
        ),
        EvidenceItem(
            id=str(uuid4()), kind="runtime", service_id="demo-api",
            observed_at=NOW, message="Container exited",
        ),
    )
    incident = detect_incident(db_path, evidence=evidence)
    assert client.post(f"/api/v1/incidents/{incident.id}/investigate", json={}).status_code == 202
    report = wait_for_report(client, incident.id, state="awaiting_approval")
    return report, clock


def test_investigation_persists_policy_proposal_with_fresh_trusted_facts(pending_proposal, db_path):
    report, _ = pending_proposal
    assert report["incident"]["proposal"] == {
        "id": report["incident"]["proposal"]["id"],
        "action": "restart_demo_api",
        "target": "demo-api",
        "expires_at": "2026-12-28T09:02:00Z",
    }
    assert report["audit"][-1]["event_type"] == "awaiting_approval"
    assert db.claim_recovery_action(db_path, now=NOW) is None


def approval_context(pending_proposal):
    report, clock = pending_proposal
    incident = report["incident"]
    return f"/api/v1/incidents/{incident['id']}", {"proposal_id": incident["proposal"]["id"]}, clock


def queued_actions(path):
    with closing(db.connect(path)) as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM actions")]


@pytest.mark.parametrize(("decision", "status", "state"), [
    ("approve", 202, "approved"),
    ("reject", 200, "needs_review"),
])
def test_proposal_decision_returns_saved_incident_and_audit(
    client, db_path, pending_proposal, decision, status, state,
):
    path, body, _ = approval_context(pending_proposal)
    origin = "http://localhost:5173"
    response = client.post(f"{path}/{decision}", json=body, headers={"Origin": origin})
    assert response.status_code == status
    assert response.headers["access-control-allow-origin"] == origin
    saved = response.json()
    assert saved["state"] == state
    assert saved["proposal"] == pending_proposal[0]["incident"]["proposal"]
    report = client.get(f"{path}/report").json()
    assert report["incident"] == saved
    event = report["audit"][-1]
    assert event["event_type"] == ("approved" if decision == "approve" else "rejected")
    assert event["detail"] == (
        "Human approval received" if decision == "approve" else "Human rejected the proposal"
    )
    if decision == "approve":
        action, = queued_actions(db_path)
        assert (action["id"], action["incident_id"], action["type"], action["target"]) == (
            body["proposal_id"], saved["id"], "restart_demo_api", "demo-api",
        )
        assert (action["status"], action["claimed_at"], action["result_json"]) == ("approved", None, None)
        assert datetime.fromisoformat(action["expires_at"]) == datetime.fromisoformat(saved["proposal"]["expires_at"])
    else:
        assert queued_actions(db_path) == []
    for operation in ("approve", "reject"):
        assert client.post(f"{path}/{operation}", json=body).status_code == 409
    assert client.get(f"{path}/report").json() == report


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_proposal_decision_errors_for_missing_ids_mismatch_and_wrong_state(
    client, db_path, pending_proposal, decision,
):
    path, body, clock = approval_context(pending_proposal)
    unknown = client.post(f"/api/v1/incidents/missing/{decision}", json=body)
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Incident not found"})
    assert client.post(f"{path}/{decision}", json={"proposal_id": str(uuid4())}).status_code == 409
    clock[0] = NOW + timedelta(seconds=6)
    other = detect_incident(db_path, "demo-dependency", at=clock[0])
    assert client.post(f"/api/v1/incidents/{other.id}/{decision}", json=body).status_code == 409
    assert client.get(f"{path}/report").json() == pending_proposal[0]
    assert queued_actions(db_path) == []


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize(("headers", "content", "status"), [
    ({"Origin": "http://localhost:5174", "Content-Type": "application/json"}, "{", 403),
    ({"Origin": "null", "Content-Type": "application/json"}, "{}", 403),
    ({"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"}, "{}", 403),
    ({"Content-Type": "text/plain"}, "{}", 422),
    ({}, "{}", 422),
    ({"Content-Type": "application/json"}, "{}", 422),
    ({"Content-Type": "application/json"}, '{"proposal_id":""}', 422),
    ({"Content-Type": "application/json"}, '{"proposal_id":42}', 422),
    ({"Content-Type": "application/json"}, '{"proposal_id":"x","private-input":"secret"}', 422),
    ({"Content-Type": "application/json"}, "{", 422),
])
def test_proposal_decision_rejects_invalid_request_before_writes(
    client, db_path, pending_proposal, decision, headers, content, status,
):
    path, _, _ = approval_context(pending_proposal)
    response = client.post(f"{path}/{decision}", headers=headers, content=content)
    assert response.status_code == status
    assert isinstance(response.json()["detail"], str)
    assert "private-input" not in response.text and "secret" not in response.text
    assert client.get(f"{path}/report").json() == pending_proposal[0]
    assert queued_actions(db_path) == []


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_matching_pending_proposal_expires_at_deadline_once(client, db_path, pending_proposal, decision):
    path, body, clock = approval_context(pending_proposal)
    clock[0] = datetime.fromisoformat(pending_proposal[0]["incident"]["proposal"]["expires_at"])
    assert client.post(f"{path}/{decision}", json=body).status_code == 409
    assert client.post(f"{path}/{decision}", json=body).status_code == 409
    report = client.get(f"{path}/report").json()
    assert report["incident"]["state"] == "needs_review"
    assert [event["event_type"] for event in report["audit"]].count("expired") == 1
    assert queued_actions(db_path) == []


def record_status(path, service_id, at, *, healthy):
    db.record_probe(path, Probe(
        service_id=service_id, observed_at=at, healthy=healthy,
        status_code=200 if healthy else None, latency_ms=5,
        error_kind=None if healthy else "connection_error",
    ))


def record_runtime(path, at, state):
    db.save_runtime_observation(path, RuntimeObservation(
        service_id="demo-api", observed_at=at, state=state, logs=[],
    ))


@pytest.mark.parametrize("condition", [
    "recovered", "refailed", "dependency_unhealthy", "api_stale", "dependency_stale",
    "runtime_stale", "runtime_running", "runtime_interrupted", "unsupported_diagnosis", "legacy",
])
def test_approval_rechecks_current_policy_even_for_a_valid_proposal(
    client, db_path, pending_proposal, condition,
):
    path, body, clock = approval_context(pending_proposal)
    clock[0] = NOW + timedelta(seconds=8)
    if condition == "refailed":
        record_status(db_path, "demo-api", NOW + timedelta(seconds=1), healthy=True)
    if condition == "runtime_interrupted":
        record_runtime(db_path, NOW + timedelta(seconds=1), "unknown")
    for seconds in (2, 4, 6, 8):
        at = NOW + timedelta(seconds=seconds)
        if condition != "api_stale":
            record_status(db_path, "demo-api", at, healthy=condition == "recovered")
        if condition != "dependency_stale":
            record_status(db_path, "demo-dependency", at, healthy=condition != "dependency_unhealthy")
        if condition != "runtime_stale":
            record_runtime(db_path, at, "running" if condition == "runtime_running" else "exited")
    if condition in {"unsupported_diagnosis", "legacy"}:
        incident = pending_proposal[0]["incident"]
        with closing(db.connect(db_path)) as connection, connection:
            if condition == "legacy":
                connection.execute(
                    "UPDATE incidents SET snapshot_collected_at = NULL WHERE id = ?", (incident["id"],)
                )
            else:
                diagnosis = {**incident["diagnosis"], "evidence_ids": ["fabricated"]}
                connection.execute(
                    "UPDATE incidents SET diagnosis_json = ? WHERE id = ?",
                    (json.dumps(diagnosis), incident["id"]),
                )

    assert client.post(f"{path}/approve", json=body).status_code == 409
    latest = client.get(f"{path}/report").json()
    assert latest["incident"]["state"] == "awaiting_approval"
    assert latest["audit"] == pending_proposal[0]["audit"]
    assert queued_actions(db_path) == []


def test_approval_accepts_fresh_corroboration_without_extending_proposal(client, db_path, pending_proposal):
    path, body, clock = approval_context(pending_proposal)
    for seconds in (2, 4, 6, 8):
        at = NOW + timedelta(seconds=seconds)
        record_status(db_path, "demo-api", at, healthy=False)
        record_status(db_path, "demo-dependency", at, healthy=True)
        record_runtime(db_path, at, "exited")
    clock[0] = at
    response = client.post(f"{path}/approve", json=body)
    assert response.status_code == 202
    assert response.json()["proposal"] == pending_proposal[0]["incident"]["proposal"]
    action, = queued_actions(db_path)
    assert datetime.fromisoformat(action["approved_at"]) == at
    assert datetime.fromisoformat(action["expires_at"]) == NOW + timedelta(seconds=120)


@pytest.mark.parametrize("decisions", [
    ["approve", "approve", "approve", "approve"],
    ["approve", "reject", "approve", "reject"],
])
def test_concurrent_http_decisions_have_one_winner(client, db_path, pending_proposal, decisions):
    path, body, _ = approval_context(pending_proposal)
    start = Barrier(len(decisions))

    def send(decision):
        start.wait(timeout=5)
        return client.post(f"{path}/{decision}", json=body).status_code

    with ThreadPoolExecutor(max_workers=len(decisions)) as executor:
        statuses = list(executor.map(send, decisions))
    assert statuses.count(409) == len(decisions) - 1
    report = client.get(f"{path}/report").json()
    if 202 in statuses:
        assert report["incident"]["state"] == "approved"
        assert report["audit"][-1]["event_type"] == "approved"
        assert len(queued_actions(db_path)) == 1
    else:
        assert 200 in statuses
        assert report["incident"]["state"] == "needs_review"
        assert report["audit"][-1]["event_type"] == "rejected"
        assert queued_actions(db_path) == []
    assert len(report["audit"]) == len(pending_proposal[0]["audit"]) + 1


def test_action_insert_failure_returns_503_and_rolls_back_approval(client, db_path, pending_proposal):
    path, body, _ = approval_context(pending_proposal)
    with closing(db.connect(db_path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER fail_approval_enqueue BEFORE INSERT ON actions
            BEGIN SELECT RAISE(ABORT, 'private database details'); END
            """
        )
    response = client.post(f"{path}/approve", json=body)
    assert (response.status_code, response.json()) == (503, {"detail": "Database unavailable"})
    assert client.get(f"{path}/report").json() == pending_proposal[0]
    assert queued_actions(db_path) == []


@pytest.mark.parametrize("failure", ["exception", "timeout", "unknown_evidence"])
def test_background_failure_persists_safe_fallback(client, db_path, inject_diagnosis, monkeypatch, failure):
    cancelled = Event()

    async def diagnose(evidence, service_id):
        if failure == "exception":
            raise RuntimeError("private provider error")
        if failure == "timeout":
            try:
                await asyncio.sleep(30)
            finally:
                cancelled.set()
        return Diagnosis(
            suspected_cause="Fabricated source", evidence_ids=["missing"], certainty="supported",
            recommended_action="restart_demo_api", source="stub", summary="private fabricated details",
        )

    inject_diagnosis(diagnose)
    monkeypatch.setattr(main, "_INVESTIGATION_TIMEOUT_SECONDS", 0.05)
    incident = detect_incident(db_path)
    assert client.post(f"/api/v1/incidents/{incident.id}/investigate", json={}).status_code == 202
    report = wait_for_report(client, incident.id)
    saved = report["incident"]
    assert saved["diagnosis"]["certainty"] == "unknown"
    assert saved["diagnosis"]["source"] == "fallback"
    assert saved["diagnosis"]["recommended_action"] == "none"
    assert saved["diagnosis"]["evidence_ids"] == []
    assert saved["proposal"] is None
    assert "private" not in str(report)
    if failure == "timeout":
        assert cancelled.is_set()


def test_claim_database_error_returns_503(client, db_path, monkeypatch):
    incident = detect_incident(db_path)

    def unavailable(*args):
        raise sqlite3.OperationalError("private database details")

    monkeypatch.setattr(db, "claim_investigation", unavailable)
    response = client.post(f"/api/v1/incidents/{incident.id}/investigate", json={})
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
    assert db.get_incident(db_path, incident.id).state == "detected"


def test_background_write_failure_is_reconciled_at_restart(db_path, monkeypatch):
    write_attempted = Event()

    def unavailable(*args, **kwargs):
        write_attempted.set()
        raise sqlite3.OperationalError("private database details")

    with monkeypatch.context() as patch:
        patch.setattr(db, "finish_investigation", unavailable)
        with TestClient(app) as client:
            incident = detect_incident(db_path)
            assert client.post(f"/api/v1/incidents/{incident.id}/investigate", json={}).status_code == 202
            assert write_attempted.wait(timeout=5)
            assert db.get_incident(db_path, incident.id).state == "investigating"
    with TestClient(app) as client:
        report = client.get(f"/api/v1/incidents/{incident.id}/report").json()
        assert report["incident"]["state"] == "needs_review"
        assert report["audit"][-1]["event_type"] == "investigation_interrupted"
