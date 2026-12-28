import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

from backend.db import BUSY_TIMEOUT_SECONDS, connect, init_db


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
