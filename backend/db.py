"""Shared SQLite storage for the control plane and monitor."""

import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from .schemas import EvidenceItem, EvidenceSnapshot, Incident, Probe, RuntimeObservation, ServiceStatus


BUSY_TIMEOUT_SECONDS = 5.0
_INCIDENT_THRESHOLD = 3
_EVIDENCE_ADAPTER = TypeAdapter(EvidenceSnapshot)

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


def get_latest_service_status(db_path: Path | str, service_id: str) -> ServiceStatus | None:
    """Return the most recent persisted probe, or a pre-probe status for a seeded service."""
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            """
            SELECT id, healthy, status_code, latency_ms, observed_at, error_kind, consecutive_failures
            FROM services WHERE id = ?
            """,
            (service_id,),
        ).fetchone()
    if row is None:
        return None
    fields = dict(row)
    if fields["healthy"] is not None:
        fields["healthy"] = bool(fields["healthy"])
    return ServiceStatus.model_validate(fields)


def save_runtime_observation(db_path: Path | str, observation: RuntimeObservation) -> None:
    """Store an already sanitized observation. Replay of the same timestamp is a no-op."""
    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            """
            INSERT INTO runtime_observations (service_id, state, observed_at, logs_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (service_id, observed_at) DO NOTHING
            """,
            (
                observation.service_id,
                observation.state,
                _storage_timestamp(observation.observed_at),
                json.dumps(observation.logs, ensure_ascii=False),
            ),
        )


def get_latest_runtime_observation(
    db_path: Path | str, service_id: str
) -> RuntimeObservation | None:
    """Return the latest recorded runtime observation, regardless of its age."""
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            """
            SELECT service_id, state, observed_at, logs_json
            FROM runtime_observations WHERE service_id = ?
            ORDER BY observed_at DESC LIMIT 1
            """,
            (service_id,),
        ).fetchone()
    if row is None:
        return None
    return RuntimeObservation(
        service_id=row["service_id"],
        state=row["state"],
        observed_at=row["observed_at"],
        logs=json.loads(row["logs_json"]),
    )


def record_probe(
    db_path: Path | str, probe: Probe, *, evidence: Sequence[EvidenceItem] = ()
) -> Incident | None:
    """Persist a new probe and return the incident only if this call opened one."""
    snapshot = _EVIDENCE_ADAPTER.validate_python(evidence)
    for item in snapshot:
        UUID(item.id)

    observed_at = _storage_timestamp(probe.observed_at)
    failed = not probe.healthy or probe.error_kind == "slow"
    with closing(connect(db_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute(
            "SELECT observed_at, consecutive_failures FROM services WHERE id = ?",
            (probe.service_id,),
        ).fetchone()
        latest = previous["observed_at"]
        if latest is not None and probe.observed_at <= datetime.fromisoformat(latest):
            return None

        streak = previous["consecutive_failures"] + 1 if failed else 0
        connection.execute(
            """
            UPDATE services
            SET observed_at = ?, status_code = ?, latency_ms = ?, healthy = ?, error_kind = ?,
                consecutive_failures = ?, last_observed_healthy = ?
            WHERE id = ?
            """,
            (
                observed_at,
                probe.status_code,
                probe.latency_ms,
                probe.healthy,
                probe.error_kind,
                streak,
                not failed,
                probe.service_id,
            ),
        )
        # The threshold is crossed once per streak, even if the incident becomes terminal.
        if streak == _INCIDENT_THRESHOLD:
            return _open_incident(connection, probe, snapshot)
    return None


def _open_incident(
    connection: sqlite3.Connection, probe: Probe, evidence: list[EvidenceItem]
) -> Incident | None:
    if not evidence:
        result = probe.error_kind or "unhealthy"
        evidence = [
            EvidenceItem(
                id=str(uuid4()),
                kind="probe",
                service_id=probe.service_id,
                message=f"Probe reported {result}",
                observed_at=probe.observed_at,
            )
        ]
    incident = Incident(
        id=str(uuid4()),
        service_id=probe.service_id,
        state="detected",
        created_at=probe.observed_at,
        updated_at=probe.observed_at,
        evidence=evidence,
    )
    observed_at = _storage_timestamp(probe.observed_at)
    inserted = connection.execute(
        """
        INSERT INTO incidents (id, service_id, state, created_at, updated_at, evidence_json)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
        """,
        (
            incident.id,
            incident.service_id,
            incident.state,
            observed_at,
            observed_at,
            _EVIDENCE_ADAPTER.dump_json(incident.evidence).decode("utf-8"),
        ),
    )
    if inserted.rowcount == 0:
        return None

    connection.execute(
        """
        INSERT INTO audit_events (id, incident_id, event_type, occurred_at, detail_json)
        VALUES (?, ?, 'detected', ?, ?)
        """,
        (
            str(uuid4()),
            incident.id,
            observed_at,
            json.dumps({"message": "Monitor observed three consecutive failed or slow probes"}),
        ),
    )
    return incident


def _storage_timestamp(value: datetime) -> str:
    """Use fixed-width UTC text so SQLite sorts by observation time."""
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")
