import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.main import app
from backend.schemas import Probe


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


def detect_incident(path):
    for seconds in (-4, -2, 0):
        incident = db.record_probe(
            path,
            Probe(
                service_id="demo-api",
                observed_at=NOW + timedelta(seconds=seconds),
                status_code=None,
                latency_ms=None,
                healthy=False,
                error_kind="connection_error",
            ),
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
    assert preflight.headers["access-control-allow-methods"] == "GET"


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


def test_mutation_routes_are_absent(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {
        "/health", "/api/v1/services", "/api/v1/incidents",
        "/api/v1/incidents/{id}", "/api/v1/incidents/{id}/report",
    }
    assert all(set(methods) == {"get"} for methods in paths.values())
    for operation in ("investigate", "approve", "reject"):
        assert client.post(f"/api/v1/incidents/some-id/{operation}", json={}).status_code == 404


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
