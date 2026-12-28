"""Shared SQLite connections and schema initialization."""

import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep


BUSY_TIMEOUT_SECONDS = 5.0

_SCHEMA = """
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS services (
    id TEXT NOT NULL PRIMARY KEY,
    observed_at TEXT,
    status_code INTEGER,
    latency_ms REAL CHECK (latency_ms >= 0),
    healthy INTEGER CHECK (healthy IN (0, 1)),
    error_kind TEXT CHECK (error_kind IN ('timeout', 'connection_error', 'http_error', 'slow')),
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    last_observed_healthy INTEGER CHECK (last_observed_healthy IN (0, 1))
);

CREATE TABLE IF NOT EXISTS runtime_observations (
    service_id TEXT NOT NULL REFERENCES services(id) CHECK (service_id = 'demo-api'),
    state TEXT NOT NULL CHECK (state IN ('running', 'exited', 'unknown')),
    observed_at TEXT NOT NULL,
    logs_json TEXT NOT NULL,
    PRIMARY KEY (service_id, observed_at)
);

CREATE TABLE IF NOT EXISTS incidents (
    id TEXT NOT NULL PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(id),
    state TEXT NOT NULL CHECK (
        state IN (
            'detected', 'investigating', 'awaiting_approval', 'needs_review',
            'approved', 'recovering', 'verifying', 'recovered', 'failed'
        )
    ),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    diagnosis_json TEXT,
    proposal_json TEXT,
    verification_json TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_incident_per_service
    ON incidents(service_id)
    WHERE state IN (
        'detected', 'investigating', 'awaiting_approval', 'approved', 'recovering', 'verifying'
    );

CREATE TABLE IF NOT EXISTS actions (
    id TEXT NOT NULL PRIMARY KEY,
    incident_id TEXT NOT NULL UNIQUE REFERENCES incidents(id),
    type TEXT NOT NULL CHECK (type = 'restart_demo_api'),
    target TEXT NOT NULL REFERENCES services(id) CHECK (target = 'demo-api'),
    approved_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL,
    claimed_at TEXT,
    result_json TEXT
);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT NOT NULL PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id),
    event_type TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail_json TEXT NOT NULL
);

INSERT INTO services (id) VALUES ('demo-api'), ('demo-dependency')
ON CONFLICT (id) DO NOTHING;

COMMIT;
"""


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a connection owned by the calling thread, with foreign keys and a busy timeout."""
    connection = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_SECONDS)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.row_factory = sqlite3.Row
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def init_db(db_path: Path | str) -> None:
    """Enable WAL and atomically initialize the shared database without resetting its data."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as connection:
        _enable_wal(connection)
        connection.executescript(_SCHEMA)


def _enable_wal(connection: sqlite3.Connection) -> None:
    # Concurrent first-time WAL switches can return SQLITE_BUSY without waiting.
    deadline = monotonic() + BUSY_TIMEOUT_SECONDS
    while True:
        try:
            mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        except sqlite3.OperationalError as error:
            remaining = deadline - monotonic()
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or remaining <= 0:
                raise
            sleep(min(0.05, remaining))
        else:
            if mode != "wal":
                raise sqlite3.OperationalError("Could not enable WAL for the CloudPilot database")
            return
