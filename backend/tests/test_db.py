import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest

from backend.db import (
    BUSY_TIMEOUT_SECONDS,
    connect,
    get_latest_runtime_observation,
    get_latest_service_status,
    init_db,
    record_probe,
    save_runtime_observation,
)
from backend.schemas import EvidenceItem, Probe, RuntimeObservation


OBSERVED_AT = "2026-12-27T15:00:00Z"
EXPIRES_AT = "2026-12-27T15:02:00Z"

INSERT_INCIDENT = """
    INSERT INTO incidents (id, service_id, state, created_at, updated_at, evidence_json)
    VALUES (?, 'demo-api', ?, ?, ?, '[]')
"""
INSERT_ACTION = """
    INSERT INTO actions (id, incident_id, type, target, approved_at, expires_at, status)
    VALUES (?, ?, 'restart_demo_api', 'demo-api', ?, ?, 'approved')
"""


def test_initializes_all_tables_and_configures_each_connection(tmp_path):
    path = tmp_path / "data" / "cloudpilot.db"
    init_db(path)

    with closing(connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] == BUSY_TIMEOUT_SECONDS * 1000
        tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        assert {row["name"] for row in tables} == {
            "services", "runtime_observations", "incidents", "actions", "audit_events"
        }
        services = db.execute(
            "SELECT id, healthy, observed_at, consecutive_failures FROM services ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in services] == [
            ("demo-api", None, None, 0),
            ("demo-dependency", None, None, 0),
        ]


def test_initialization_preserves_committed_data_after_reopen(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    incident_id, action_id, audit_id = (str(uuid4()) for _ in range(3))
    detail = {"message": "Human approval received"}
    logs = ["Synthetic demo process exited"]

    with closing(connect(path)) as db, db:
        db.execute("UPDATE services SET healthy = 0, consecutive_failures = 3 WHERE id = 'demo-api'")
        db.execute(
            "INSERT INTO runtime_observations VALUES ('demo-api', 'exited', ?, ?)",
            (OBSERVED_AT, json.dumps(logs)),
        )
        db.execute(INSERT_INCIDENT, (incident_id, "approved", OBSERVED_AT, OBSERVED_AT))
        db.execute(INSERT_ACTION, (action_id, incident_id, OBSERVED_AT, EXPIRES_AT))
        db.execute(
            "INSERT INTO audit_events VALUES (?, ?, 'approved', ?, ?)",
            (audit_id, incident_id, OBSERVED_AT, json.dumps(detail)),
        )

    init_db(path)
    init_db(path)
    with closing(connect(path)) as db:
        service = db.execute("SELECT * FROM services WHERE id = 'demo-api'").fetchone()
        assert (service["healthy"], service["consecutive_failures"]) == (0, 3)
        assert db.execute("SELECT count(*) FROM services").fetchone()[0] == 2
        runtime = db.execute("SELECT * FROM runtime_observations").fetchone()
        assert runtime["state"] == "exited"
        assert json.loads(runtime["logs_json"]) == logs
        incident = db.execute("SELECT * FROM incidents").fetchone()
        assert incident["id"] == incident_id
        assert incident["state"] == "approved"
        assert json.loads(incident["evidence_json"]) == []
        assert incident["verification_json"] is None
        action = db.execute("SELECT * FROM actions").fetchone()
        assert (action["id"], action["incident_id"]) == (action_id, incident_id)
        audit = db.execute("SELECT * FROM audit_events").fetchone()
        assert (audit["id"], audit["incident_id"]) == (audit_id, incident_id)
        assert json.loads(audit["detail_json"]) == detail


def test_foreign_keys_and_duplicate_constraints(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    incident_id = str(uuid4())

    with closing(connect(path)) as db, db:
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(INSERT_ACTION, (str(uuid4()), incident_id, OBSERVED_AT, EXPIRES_AT))

        db.execute(INSERT_INCIDENT, (incident_id, "approved", OBSERVED_AT, OBSERVED_AT))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(INSERT_INCIDENT, (str(uuid4()), "detected", OBSERVED_AT, OBSERVED_AT))

        db.execute(INSERT_ACTION, (str(uuid4()), incident_id, OBSERVED_AT, EXPIRES_AT))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(INSERT_ACTION, (str(uuid4()), incident_id, OBSERVED_AT, EXPIRES_AT))


def test_concurrent_connections_can_initialize_the_same_fresh_database(tmp_path):
    path = tmp_path / "data" / "cloudpilot.db"
    start = Barrier(4)

    def initialize():
        start.wait(timeout=5)
        init_db(path)

    with ThreadPoolExecutor(max_workers=4) as executor:
        jobs = [executor.submit(initialize) for _ in range(4)]
        for job in jobs:
            job.result()

    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM services").fetchone()[0] == 2


def make_probe(second, *, healthy=False, slow=False, service_id="demo-api"):
    return Probe(
        service_id=service_id,
        observed_at=datetime.fromisoformat(OBSERVED_AT) + timedelta(seconds=second),
        healthy=healthy,
        status_code=200 if healthy else None,
        latency_ms=800 if slow else 50 if healthy else None,
        error_kind="slow" if slow else None if healthy else "connection_error",
    )


def test_consecutive_failures_and_slow_probes_open_one_incident_with_evidence(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    assert get_latest_service_status(path, "demo-api").healthy is None
    assert get_latest_service_status(path, "unknown") is None

    assert record_probe(path, make_probe(0)) is None
    assert record_probe(path, make_probe(1, service_id="demo-dependency")) is None
    assert record_probe(path, make_probe(2, healthy=True, slow=True)) is None
    status = get_latest_service_status(path, "demo-api")
    assert (status.healthy, status.error_kind, status.consecutive_failures) == (True, "slow", 2)
    assert get_latest_service_status(path, "demo-dependency").consecutive_failures == 1

    third = make_probe(4)
    evidence = EvidenceItem(
        id=str(uuid4()),
        kind="probe",
        service_id=third.service_id,
        observed_at=third.observed_at,
        message="Connection refused",
    )
    incident = record_probe(path, third, evidence=[evidence])
    assert incident.state == "detected"
    assert incident.created_at == third.observed_at
    assert incident.evidence == [evidence]
    payload = evidence.model_dump(mode="json")
    assert record_probe(path, make_probe(6)) is None
    with closing(connect(path)) as db:
        row = db.execute("SELECT id, evidence_json FROM incidents").fetchone()
        assert row["id"] == incident.id
        assert json.loads(row["evidence_json"]) == [payload]
        audit = db.execute("SELECT incident_id, event_type FROM audit_events").fetchall()
        assert [tuple(event) for event in audit] == [(incident.id, "detected")]


def test_healthy_probe_resets_streak_and_replayed_probes_are_ignored(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    assert record_probe(path, make_probe(0)) is None
    assert record_probe(path, make_probe(1)) is None
    assert record_probe(path, make_probe(2, healthy=True)) is None
    assert get_latest_service_status(path, "demo-api").consecutive_failures == 0

    failed = make_probe(3)
    assert record_probe(path, failed) is None
    assert record_probe(path, failed) is None
    assert record_probe(path, make_probe(2, healthy=True)) is None
    status = get_latest_service_status(path, "demo-api")
    assert (status.observed_at, status.healthy, status.consecutive_failures) == (
        failed.observed_at, False, 1
    )
    assert record_probe(path, make_probe(4)) is None
    incident = record_probe(path, make_probe(5))
    assert incident.evidence[0].message == "Probe reported connection_error"


@pytest.mark.parametrize("terminal_state", ["needs_review", "recovered", "failed"])
def test_terminal_incident_deduplicates_until_a_new_failure_cycle(tmp_path, terminal_state):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    for second in (0, 1, 2):
        previous = record_probe(path, make_probe(second))
    with closing(connect(path)) as db, db:
        db.execute("UPDATE incidents SET state = ? WHERE id = ?", (terminal_state, previous.id))

    init_db(path)
    for second in (3, 4, 5):
        assert record_probe(path, make_probe(second)) is None
    assert get_latest_service_status(path, "demo-api").consecutive_failures == 6

    assert record_probe(path, make_probe(6, healthy=True)) is None
    assert record_probe(path, make_probe(7)) is None
    assert record_probe(path, make_probe(8)) is None
    new_incident = record_probe(path, make_probe(9))
    assert new_incident.id != previous.id


def test_new_streak_cannot_open_a_second_active_incident(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    for second in (0, 1, 2):
        record_probe(path, make_probe(second))
    record_probe(path, make_probe(3, healthy=True))
    for second in (4, 5, 6):
        assert record_probe(path, make_probe(second)) is None
    assert get_latest_service_status(path, "demo-api").consecutive_failures == 3
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM incidents").fetchone()[0] == 1


def test_concurrent_probe_writes_open_exactly_one_incident(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    record_probe(path, make_probe(0))
    record_probe(path, make_probe(1))
    start = Barrier(4)

    def record(second):
        start.wait(timeout=5)
        return record_probe(path, make_probe(second))

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(record, [2, 2, 3, 4]))
    assert len([incident for incident in results if incident is not None]) == 1
    assert get_latest_service_status(path, "demo-api").observed_at == make_probe(4).observed_at
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM incidents").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM audit_events").fetchone()[0] == 1


def test_audit_write_failure_rolls_back_incident_and_probe(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    record_probe(path, make_probe(0))
    record_probe(path, make_probe(1))
    with closing(connect(path)) as db, db:
        db.execute(
            """
            CREATE TRIGGER reject_audit BEFORE INSERT ON audit_events
            BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        record_probe(path, make_probe(2))
    assert get_latest_service_status(path, "demo-api").consecutive_failures == 2
    with closing(connect(path)) as db, db:
        assert db.execute("SELECT count(*) FROM incidents").fetchone()[0] == 0
        db.execute("DROP TRIGGER reject_audit")
    assert record_probe(path, make_probe(2)).state == "detected"


def test_failure_streak_survives_monitor_process_exit(tmp_path):
    path = tmp_path / "cloudpilot.db"
    monitor = """
import sys
from backend.db import init_db, record_probe
from backend.schemas import Probe

path = sys.argv[1]
init_db(path)
for second in (0, 1):
    probe = Probe(
        service_id="demo-api", observed_at=f"2026-12-27T15:00:0{second}Z",
        status_code=None, latency_ms=None, healthy=False, error_kind="connection_error",
    )
    assert record_probe(path, probe) is None
"""
    subprocess.run([sys.executable, "-c", monitor, str(path)], check=True, timeout=10)
    init_db(path)
    assert get_latest_service_status(path, "demo-api").consecutive_failures == 2
    assert record_probe(path, make_probe(2)).state == "detected"


def test_runtime_lookup_keeps_newest_observation_and_survives_reinitialization(tmp_path):
    path = tmp_path / "cloudpilot.db"
    init_db(path)
    assert get_latest_runtime_observation(path, "demo-api") is None
    old = RuntimeObservation(service_id="demo-api", state="running", observed_at=OBSERVED_AT, logs=[])
    newest = RuntimeObservation(
        service_id="demo-api",
        state="exited",
        observed_at="2026-12-27T15:00:00.000001Z",
        logs=["Synthetic demo process exited"],
    )
    save_runtime_observation(path, newest)
    save_runtime_observation(path, old)
    save_runtime_observation(path, newest)
    init_db(path)

    assert get_latest_runtime_observation(path, "demo-api") == newest
    assert get_latest_runtime_observation(path, "demo-dependency") is None
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM runtime_observations").fetchone()[0] == 2
