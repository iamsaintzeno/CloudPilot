"""Shared SQLite storage for the control plane and monitor."""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic, sleep
from typing import Literal
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from .policy import FRESHNESS, propose_recovery
from .schemas import (
    AuditEvent,
    Diagnosis,
    EvidenceItem,
    EvidenceSnapshot,
    Incident,
    IncidentReport,
    IncidentState,
    Probe,
    Proposal,
    RuntimeObservation,
    ServiceStatus,
    UtcTimestamp,
    Verification,
)


BUSY_TIMEOUT_SECONDS = 5.0
_INCIDENT_THRESHOLD = 3
_EVIDENCE_ADAPTER = TypeAdapter(EvidenceSnapshot)
_TIMESTAMP_ADAPTER = TypeAdapter(UtcTimestamp)


@dataclass(frozen=True)
class ClaimedAction:
    id: str
    incident_id: str
    type: Literal["restart_demo_api"]
    target: Literal["demo-api"]
    approved_at: datetime
    expires_at: datetime
    claimed_at: datetime

_SCHEMA = """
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

CREATE UNIQUE INDEX IF NOT EXISTS one_restart_attempt_per_incident
    ON audit_events(incident_id) WHERE event_type = 'restart_attempt_started';

INSERT INTO services (id) VALUES ('demo-api'), ('demo-dependency')
ON CONFLICT (id) DO NOTHING;
"""

_POLICY_COLUMNS = {
    "services": ("failure_episode_started_at",),
    "incidents": ("snapshot_collected_at", "failure_episode_started_at", "snapshot_probe_error_kind"),
}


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
        with connection:
            connection.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
            for table, columns in _POLICY_COLUMNS.items():
                existing = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                for column in columns:
                    if column not in existing:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")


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
    return _service_status_from_row(row) if row is not None else None


def list_service_statuses(db_path: Path | str) -> list[ServiceStatus]:
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            """
            SELECT id, healthy, status_code, latency_ms, observed_at, error_kind, consecutive_failures
            FROM services ORDER BY id
            """
        ).fetchall()
    return [_service_status_from_row(row) for row in rows]


def _service_status_from_row(row: sqlite3.Row) -> ServiceStatus:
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
    return _runtime_observation_from_row(row)


def _runtime_observation_from_row(row: sqlite3.Row) -> RuntimeObservation:
    return RuntimeObservation(
        service_id=row["service_id"],
        state=row["state"],
        observed_at=row["observed_at"],
        logs=json.loads(row["logs_json"]),
    )


def get_episode_runtime_observations(
    db_path: Path | str, probe: Probe, latest: RuntimeObservation, *, now: datetime,
) -> list[RuntimeObservation]:
    """Return the fresh, uninterrupted runtime observations eligible to supply logs."""
    if latest.service_id != probe.service_id or latest.state == "unknown" or latest.observed_at > now:
        return []
    with closing(connect(db_path)) as connection:
        connection.execute("BEGIN")
        previous = connection.execute(
            "SELECT observed_at, failure_episode_started_at FROM services WHERE id = ?",
            (probe.service_id,),
        ).fetchone()
        previous_at = datetime.fromisoformat(previous["observed_at"]) if previous["observed_at"] else None
        if previous_at is not None and probe.observed_at <= previous_at:
            return []
        episode_start = _failure_episode_start(probe, previous_at, previous["failure_episode_started_at"])
        if episode_start is None:
            return []
        since = max(episode_start, _storage_timestamp(now - FRESHNESS))
        rows = connection.execute(
            """
            SELECT service_id, state, observed_at, logs_json
            FROM runtime_observations
            WHERE service_id = ? AND observed_at BETWEEN ? AND ?
            ORDER BY observed_at DESC
            """,
            (probe.service_id, since, _storage_timestamp(latest.observed_at)),
        )
        observations = []
        for row in rows:
            if row["state"] != latest.state:
                # A state change or unknown reading breaks runtime continuity.
                break
            observations.append(_runtime_observation_from_row(row))
        return observations


def _failure_episode_start(
    probe: Probe, previous_at: datetime | None, previous_start: str | None,
) -> str | None:
    if probe.healthy or probe.status_code is not None or probe.error_kind not in {"connection_error", "timeout"}:
        return None
    if (
        previous_start is not None and previous_at is not None
        and probe.observed_at - previous_at <= FRESHNESS
    ):
        return previous_start
    return _storage_timestamp(probe.observed_at)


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
            "SELECT observed_at, consecutive_failures, failure_episode_started_at FROM services WHERE id = ?",
            (probe.service_id,),
        ).fetchone()
        latest = previous["observed_at"]
        previous_at = datetime.fromisoformat(latest) if latest is not None else None
        if previous_at is not None and probe.observed_at <= previous_at:
            return None

        streak = previous["consecutive_failures"] + 1 if failed else 0
        episode_started_at = _failure_episode_start(probe, previous_at, previous["failure_episode_started_at"])
        connection.execute(
            """
            UPDATE services
            SET observed_at = ?, status_code = ?, latency_ms = ?, healthy = ?, error_kind = ?,
                consecutive_failures = ?, last_observed_healthy = ?, failure_episode_started_at = ?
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
                episode_started_at,
                probe.service_id,
            ),
        )
        # The threshold is crossed once per streak, even if the incident becomes terminal.
        if streak == _INCIDENT_THRESHOLD:
            collected_at = _operation_time(None)
            return _open_incident(connection, probe, snapshot, collected_at, episode_started_at)
    return None


def _open_incident(
    connection: sqlite3.Connection,
    probe: Probe,
    evidence: list[EvidenceItem],
    collected_at: datetime,
    episode_started_at: str | None,
) -> Incident | None:
    evidence = [
        item for item in evidence
        if item.kind != "log" or timedelta(0) <= collected_at - item.observed_at <= FRESHNESS
    ]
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
        INSERT INTO incidents (
            id, service_id, state, created_at, updated_at, evidence_json,
            snapshot_collected_at, failure_episode_started_at, snapshot_probe_error_kind
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
        """,
        (
            incident.id,
            incident.service_id,
            incident.state,
            observed_at,
            observed_at,
            _EVIDENCE_ADAPTER.dump_json(incident.evidence).decode("utf-8"),
            _storage_timestamp(collected_at),
            episode_started_at,
            probe.error_kind,
        ),
    )
    if inserted.rowcount == 0:
        return None

    _write_audit(
        connection,
        incident.id,
        "detected",
        observed_at,
        "Monitor observed three consecutive failed or slow probes",
    )
    return incident


def _write_audit(
    connection: sqlite3.Connection, incident_id: str, event_type: str, at: str, detail: str
) -> None:
    connection.execute(
        """
        INSERT INTO audit_events (id, incident_id, event_type, occurred_at, detail_json)
        VALUES (?, ?, ?, ?, ?)
        """,
        (str(uuid4()), incident_id, event_type, at, json.dumps({"message": detail})),
    )


def _storage_timestamp(value: datetime) -> str:
    """Use fixed-width UTC text so SQLite sorts by observation time."""
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _operation_time(now: datetime | None) -> datetime:
    return datetime.now(timezone.utc) if now is None else _TIMESTAMP_ADAPTER.validate_python(now)


@contextmanager
def _write_transaction(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    with closing(connect(db_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        yield connection


def _load_incident(connection: sqlite3.Connection, incident_id: str) -> Incident | None:
    row = connection.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    return _incident_from_row(row) if row is not None else None


def _incident_from_row(row: sqlite3.Row) -> Incident:
    fields = dict(row)
    for column in _POLICY_COLUMNS["incidents"]:
        fields.pop(column, None)
    for field in ("evidence", "diagnosis", "proposal", "verification"):
        value = fields.pop(f"{field}_json")
        fields[field] = json.loads(value) if value is not None else None
    return Incident.model_validate(fields)


def get_incident(db_path: Path | str, incident_id: str) -> Incident | None:
    with closing(connect(db_path)) as connection:
        return _load_incident(connection, incident_id)


def list_recent_incidents(db_path: Path | str) -> list[Incident]:
    """Return the newest 50 incidents by creation time, with ties in insertion order."""
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            """
            SELECT * FROM incidents
            ORDER BY replace(replace(created_at, '+00:00', ''), 'Z', '') DESC, rowid DESC
            LIMIT 50
            """
        ).fetchall()
    return [_incident_from_row(row) for row in rows]


def get_incident_report(db_path: Path | str, incident_id: str) -> IncidentReport | None:
    """Read the incident and its audit trail from the same SQLite snapshot."""
    with closing(connect(db_path)) as connection, connection:
        connection.execute("BEGIN")
        incident = _load_incident(connection, incident_id)
        if incident is None:
            return None
        rows = connection.execute(
            "SELECT * FROM audit_events WHERE incident_id = ? ORDER BY rowid", (incident_id,)
        ).fetchall()
        audit = [
            AuditEvent(
                id=row["id"],
                event_type=row["event_type"],
                occurred_at=row["occurred_at"],
                detail=json.loads(row["detail_json"])["message"],
            )
            for row in rows
        ]
        return IncidentReport(incident=incident, audit=audit)


def _change_incident(
    connection: sqlite3.Connection,
    incident_id: str,
    expected: IncidentState,
    state: IncidentState,
    at: str,
    *,
    detail: str,
    event_type: str | None = None,
    diagnosis: Diagnosis | None = None,
    proposal: Proposal | None = None,
    verification: Verification | None = None,
) -> bool:
    changed = connection.execute(
        """
        UPDATE incidents SET state = ?, updated_at = ?,
            diagnosis_json = COALESCE(?, diagnosis_json),
            proposal_json = COALESCE(?, proposal_json),
            verification_json = COALESCE(?, verification_json)
        WHERE id = ? AND state = ?
        """,
        (
            state,
            at,
            diagnosis.model_dump_json() if diagnosis is not None else None,
            proposal.model_dump_json() if proposal is not None else None,
            verification.model_dump_json() if verification is not None else None,
            incident_id,
            expected,
        ),
    )
    if changed.rowcount != 1:
        return False
    _write_audit(connection, incident_id, event_type or state, at, detail)
    return True


def claim_investigation(
    db_path: Path | str, incident_id: str, *, now: datetime | None = None
) -> Incident | None:
    """Claim a detected incident once. A stale or unknown incident returns None."""
    with _write_transaction(db_path) as connection:
        if not _change_incident(
            connection, incident_id, "detected", "investigating",
            _storage_timestamp(_operation_time(now)), detail="Human requested investigation",
        ):
            return None
        return _load_incident(connection, incident_id)


def finish_investigation(
    db_path: Path | str,
    incident_id: str,
    diagnosis: Diagnosis,
    *,
    proposal: Proposal | None = None,
    now: datetime | None = None,
    apply_recovery_policy: bool = False,
) -> Incident | None:
    """Store a prepared diagnosis and optional policy-approved proposal."""
    if apply_recovery_policy and proposal is not None:
        raise ValueError("Policy evaluation requires a server-generated proposal")
    with _write_transaction(db_path) as connection:
        at = _operation_time(now)
        row = connection.execute(
            """
            SELECT incidents.service_id, services.last_observed_healthy
            FROM incidents JOIN services ON services.id = incidents.service_id
            WHERE incidents.id = ? AND incidents.state = 'investigating'
            """,
            (incident_id,),
        ).fetchone()
        if row is None:
            return None
        if apply_recovery_policy and not row["last_observed_healthy"]:
            incident = _load_incident(connection, incident_id)
            if incident is not None:
                proposal = _evaluate_recovery_proposal(connection, incident, diagnosis, at)
        if row["last_observed_healthy"]:
            proposal = None
            detail = "Service returned to health without a CloudPilot action"
        elif proposal is None:
            detail = "Investigation completed without a recovery proposal"
        elif (
            proposal.target != row["service_id"]
            or proposal.expires_at <= at
            or diagnosis.certainty != "supported"
            or diagnosis.recommended_action != proposal.action
        ):
            return None
        else:
            detail = "Investigation completed with a recovery proposal"
        state = "awaiting_approval" if proposal is not None else "needs_review"
        if not _change_incident(
            connection, incident_id, "investigating", state, _storage_timestamp(at),
            detail=detail, diagnosis=diagnosis, proposal=proposal,
        ):
            return None
        return _load_incident(connection, incident_id)


def _evaluate_recovery_proposal(
    connection: sqlite3.Connection,
    incident: Incident,
    diagnosis: Diagnosis,
    at: datetime,
    *,
    existing_proposal: Proposal | None = None,
    existing_state: Literal["awaiting_approval", "recovering"] = "awaiting_approval",
) -> Proposal | None:
    if incident.service_id != "demo-api" or diagnosis.recommended_action == "none":
        return None
    provenance = connection.execute(
        """
        SELECT incidents.snapshot_collected_at, incidents.failure_episode_started_at,
            incidents.snapshot_probe_error_kind,
            services.failure_episode_started_at AS current_failure_episode
        FROM incidents JOIN services ON services.id = incidents.service_id
        WHERE incidents.id = ?
        """,
        (incident.id,),
    ).fetchone()
    if (
        provenance is None
        or provenance["snapshot_collected_at"] is None
        or provenance["failure_episode_started_at"] is None
        or provenance["failure_episode_started_at"] != provenance["current_failure_episode"]
        or provenance["snapshot_probe_error_kind"] is None
    ):
        return None
    collected_at = datetime.fromisoformat(provenance["snapshot_collected_at"])
    service_rows = connection.execute(
        """
        SELECT id, healthy, status_code, latency_ms, observed_at, error_kind, consecutive_failures
        FROM services WHERE id IN ('demo-api', 'demo-dependency')
        """
    )
    statuses = {row["id"]: _service_status_from_row(row) for row in service_rows}
    observations = [
        RuntimeObservation(
            service_id=row["service_id"], state=row["state"], observed_at=row["observed_at"], logs=[]
        )
        for row in connection.execute(
            """
            SELECT service_id, state, observed_at FROM runtime_observations
            WHERE service_id = 'demo-api' AND observed_at >= ? ORDER BY observed_at DESC
            """,
            (_storage_timestamp(collected_at - FRESHNESS),),
        )
    ]
    return propose_recovery(
        incident,
        diagnosis,
        api_status=statuses.get("demo-api"),
        dependency_status=statuses.get("demo-dependency"),
        runtime=observations[0] if observations else None,
        recent_runtime_observations=observations,
        collected_at=collected_at,
        snapshot_probe_error_kind=provenance["snapshot_probe_error_kind"],
        now=at,
        existing_proposal=existing_proposal,
        existing_state=existing_state,
    )


def _pending_proposal(
    connection: sqlite3.Connection, incident_id: str, proposal_id: str
) -> Proposal | None:
    row = connection.execute(
        "SELECT proposal_json FROM incidents WHERE id = ? AND state = 'awaiting_approval'",
        (incident_id,),
    ).fetchone()
    if row is None or row["proposal_json"] is None:
        return None
    proposal = Proposal.model_validate_json(row["proposal_json"])
    return proposal if proposal.id == proposal_id else None


def approve_action(
    db_path: Path | str, incident_id: str, proposal_id: str, *, now: datetime | None = None
) -> Incident | None:
    """Revalidate current evidence, record approval and enqueue the saved proposal atomically."""
    with _write_transaction(db_path) as connection:
        at = _operation_time(now)
        proposal = _pending_proposal(connection, incident_id, proposal_id)
        if proposal is None:
            return None
        timestamp = _storage_timestamp(at)
        if proposal.expires_at <= at:
            _dismiss_pending_proposal(connection, incident_id, "expired", timestamp)
            return None
        incident = _load_incident(connection, incident_id)
        if (
            incident is None
            or incident.diagnosis is None
            or _evaluate_recovery_proposal(
                connection, incident, incident.diagnosis, at, existing_proposal=proposal
            ) is None
        ):
            return None
        if not _change_incident(
            connection, incident_id, "awaiting_approval", "approved", timestamp,
            detail="Human approval received",
        ):
            return None
        connection.execute(
            """
            INSERT INTO actions (id, incident_id, type, target, approved_at, expires_at, status)
            VALUES (?, ?, ?, ?, ?, ?, 'approved')
            """,
            (
                proposal.id, incident_id, proposal.action, proposal.target,
                timestamp, _storage_timestamp(proposal.expires_at),
            ),
        )
        return _load_incident(connection, incident_id)


def dismiss_proposal(
    db_path: Path | str,
    incident_id: str,
    proposal_id: str,
    *,
    reason: Literal["rejected", "expired"],
    now: datetime | None = None,
) -> Incident | None:
    """Move a pending proposal to review on explicit rejection or expiry."""
    if reason not in {"rejected", "expired"}:
        raise ValueError("Proposal dismissal reason must be rejected or expired")
    with _write_transaction(db_path) as connection:
        at = _operation_time(now)
        proposal = _pending_proposal(connection, incident_id, proposal_id)
        if proposal is None:
            return None
        decision = "expired" if proposal.expires_at <= at else "rejected"
        if reason == "expired" and decision != "expired":
            return None
        changed = _dismiss_pending_proposal(connection, incident_id, decision, _storage_timestamp(at))
        return _load_incident(connection, incident_id) if changed and reason == decision else None


def _dismiss_pending_proposal(
    connection: sqlite3.Connection, incident_id: str, reason: Literal["rejected", "expired"], at: str
) -> bool:
    detail = "Human rejected the proposal" if reason == "rejected" else "Recovery proposal expired"
    return _change_incident(
        connection, incident_id, "awaiting_approval", "needs_review", at,
        detail=detail, event_type=reason,
    )


def claim_recovery_action(
    db_path: Path | str, *, now: datetime | None = None
) -> ClaimedAction | None:
    """Expire overdue approvals and claim one eligible action in a single transaction."""
    with _write_transaction(db_path) as connection:
        at = _operation_time(now)
        timestamp = _storage_timestamp(at)
        rows = connection.execute(
            """
            SELECT actions.*, incidents.service_id, incidents.snapshot_collected_at,
                incidents.failure_episode_started_at, incidents.snapshot_probe_error_kind
            FROM actions JOIN incidents ON incidents.id = actions.incident_id
            WHERE actions.status = 'approved' AND actions.claimed_at IS NULL
                AND incidents.state = 'approved'
            ORDER BY actions.approved_at, actions.id
            """
        )
        for action in rows:
            expires_at = datetime.fromisoformat(action["expires_at"])
            if expires_at <= at:
                _expire_approved_action(connection, action, timestamp)
                continue
            if (
                action["service_id"] != action["target"]
                or action["snapshot_collected_at"] is None
                or action["failure_episode_started_at"] is None
                or action["snapshot_probe_error_kind"] is None
            ):
                continue
            changed = connection.execute(
                """
                UPDATE actions SET status = 'claimed', claimed_at = ?
                WHERE id = ? AND status = 'approved' AND claimed_at IS NULL
                """,
                (timestamp, action["id"]),
            )
            if changed.rowcount != 1:
                continue
            if not _change_incident(
                connection, action["incident_id"], "approved", "recovering", timestamp,
                detail="Private worker claimed the approved action",
            ):
                raise sqlite3.IntegrityError("Claimed action has no matching approved incident")
            return ClaimedAction(
                id=action["id"],
                incident_id=action["incident_id"],
                type=action["type"],
                target=action["target"],
                approved_at=datetime.fromisoformat(action["approved_at"]),
                expires_at=expires_at,
                claimed_at=at,
            )
    return None


def _expire_approved_action(connection: sqlite3.Connection, action: sqlite3.Row, at: str) -> None:
    detail = "Approved recovery action expired before it could be claimed"
    changed = connection.execute(
        """
        UPDATE actions SET status = 'expired', result_json = ?
        WHERE id = ? AND status = 'approved' AND claimed_at IS NULL
        """,
        (json.dumps({"outcome": "expired", "message": detail}), action["id"]),
    )
    if changed.rowcount == 1 and not _change_incident(
        connection, action["incident_id"], "approved", "needs_review", at,
        detail=detail, event_type="approved_action_expired",
    ):
        raise sqlite3.IntegrityError("Expired action has no matching approved incident")


def _claimed_incident_id(connection: sqlite3.Connection, action_id: str) -> str | None:
    row = connection.execute(
        "SELECT incident_id FROM actions WHERE id = ? AND status = 'claimed' AND claimed_at IS NOT NULL",
        (action_id,),
    ).fetchone()
    return row["incident_id"] if row is not None else None


def begin_recovery_execution(
    db_path: Path | str,
    claim: ClaimedAction,
    live_runtime: RuntimeObservation | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Commit the sole execution marker after checking the claim and current facts."""
    with _write_transaction(db_path) as connection:
        at = _operation_time(now)
        action = connection.execute(
            """
            SELECT actions.* FROM actions JOIN incidents ON incidents.id = actions.incident_id
            WHERE actions.id = ? AND actions.incident_id = ? AND actions.claimed_at = ?
                AND actions.status = 'claimed' AND incidents.state = 'recovering'
                AND NOT EXISTS (
                    SELECT 1 FROM audit_events WHERE incident_id = incidents.id
                        AND event_type = 'restart_attempt_started'
                )
            """,
            (claim.id, claim.incident_id, _storage_timestamp(claim.claimed_at)),
        ).fetchone()
        if action is None:
            return False

        incident = _load_incident(connection, claim.incident_id)
        failure = _execution_preflight_failure(connection, claim, action, incident, live_runtime, at)
        timestamp = _storage_timestamp(at)
        if failure is not None:
            _complete_claimed_recovery(
                connection, claim.id, claim.incident_id, "recovering", "failed", timestamp, failure,
            )
            return False
        _write_audit(
            connection, claim.incident_id, "restart_attempt_started", timestamp,
            "Private worker authorized one attempt to restart demo-api",
        )
        return True


def _execution_preflight_failure(
    connection: sqlite3.Connection,
    claim: ClaimedAction,
    action: sqlite3.Row,
    incident: Incident | None,
    live_runtime: RuntimeObservation | None,
    at: datetime,
) -> str | None:
    if (
        claim.type != "restart_demo_api"
        or action["type"] != claim.type
        or claim.target != "demo-api"
        or action["target"] != claim.target
        or _storage_timestamp(claim.approved_at) != action["approved_at"]
        or _storage_timestamp(claim.expires_at) != action["expires_at"]
        or not claim.approved_at <= claim.claimed_at <= at
        or incident is None
        or incident.service_id != claim.target
        or incident.proposal is None
        or incident.proposal.id != claim.id
        or incident.proposal.action != claim.type
        or incident.proposal.target != claim.target
        or incident.proposal.expires_at != claim.expires_at
    ):
        return "Recovery claim does not match the approved demo-api proposal"
    if claim.expires_at <= at:
        return "Recovery approval expired before execution"
    if (
        live_runtime is None
        or live_runtime.service_id != claim.target
        or live_runtime.state != "exited"
        or not timedelta(0) <= at - live_runtime.observed_at <= FRESHNESS
    ):
        return "Live Docker inspection could not confirm the exited demo-api container"
    if incident.diagnosis is None or _evaluate_recovery_proposal(
        connection, incident, incident.diagnosis, at,
        existing_proposal=incident.proposal, existing_state="recovering",
    ) is None:
        return "Current observations no longer support recovery of the same failure episode"
    return None


def mark_recovery_verifying(
    db_path: Path | str, action_id: str, *, now: datetime | None = None
) -> Incident | None:
    with _write_transaction(db_path) as connection:
        incident_id = _claimed_incident_id(connection, action_id)
        if incident_id is None or not _change_incident(
            connection, incident_id, "recovering", "verifying",
            _storage_timestamp(_operation_time(now)), detail="Recovery reported ready for verification",
        ):
            return None
        return _load_incident(connection, incident_id)


def finish_recovery(
    db_path: Path | str,
    action_id: str,
    *,
    verification: Verification | None = None,
    now: datetime | None = None,
    failure_detail: str | None = None,
    verification_deadline: float | None = None,
) -> Incident | None:
    """Record execution failure or the outcome of verification for a claimed action."""
    if verification is None:
        expected, state = "recovering", "failed"
        detail = failure_detail or "Recovery execution failed before verification"
    elif verification.healthy:
        if verification.checks < 3:
            return None
        expected, state = "verifying", "recovered"
        detail = "Recovery verified by healthy probes"
    else:
        expected, state = "verifying", "failed"
        detail = "Recovery did not pass health verification"
    with _write_transaction(db_path) as connection:
        incident_id = _claimed_incident_id(connection, action_id)
        if incident_id is None:
            return None
        at = _operation_time(now)
        if (
            verification is not None
            and verification.healthy
            and verification_deadline is not None
            and monotonic() >= verification_deadline
        ):
            state = "failed"
            detail = "Recovery verification deadline elapsed before persistence"
            verification = Verification(
                healthy=False, checks=verification.checks, checked_at=at, detail=detail,
            )
        return _complete_claimed_recovery(
            connection, action_id, incident_id, expected, state, _storage_timestamp(at),
            detail, verification=verification,
        )


def _complete_claimed_recovery(
    connection: sqlite3.Connection,
    action_id: str,
    incident_id: str,
    expected: Literal["recovering", "verifying"],
    state: Literal["recovered", "failed"],
    at: str,
    detail: str,
    *,
    verification: Verification | None = None,
) -> Incident | None:
    if not _change_incident(
        connection, incident_id, expected, state, at, detail=detail, verification=verification,
    ):
        return None
    _finish_action(connection, action_id, state, detail)
    return _load_incident(connection, incident_id)


def _finish_action(
    connection: sqlite3.Connection,
    action_id: str,
    state: Literal["recovered", "failed"],
    detail: str,
) -> None:
    changed = connection.execute(
        """
        UPDATE actions SET status = ?, result_json = ?
        WHERE id = ? AND status = 'claimed' AND claimed_at IS NOT NULL
        """,
        (
            "succeeded" if state == "recovered" else "failed",
            json.dumps({"outcome": state, "message": detail}),
            action_id,
        ),
    )
    if changed.rowcount != 1:
        raise sqlite3.IntegrityError("Recovery outcome has no matching claimed action")


def resolve_interrupted_jobs(
    db_path: Path | str, *, job: Literal["investigation", "recovery"], now: datetime | None = None
) -> int:
    """Resolve one owner's abandoned jobs at startup, after its previous instance has stopped."""
    if job == "investigation":
        in_flight, state = ("investigating",), "needs_review"
        detail = "Investigation interrupted by process restart"
    elif job == "recovery":
        in_flight, state = ("recovering", "verifying"), "failed"
        detail = "Recovery interrupted by process restart. Manual review required"
    else:
        raise ValueError("Job must be investigation or recovery")
    count = 0
    with _write_transaction(db_path) as connection:
        at = _storage_timestamp(_operation_time(now))
        placeholders = ", ".join("?" for _ in in_flight)
        rows = connection.execute(
            f"""
            SELECT incidents.id, incidents.state, actions.id AS action_id
            FROM incidents LEFT JOIN actions ON actions.incident_id = incidents.id
                AND actions.status = 'claimed' AND actions.claimed_at IS NOT NULL
            WHERE incidents.state IN ({placeholders})
            """,
            in_flight,
        ).fetchall()
        for row in rows:
            if not _change_incident(
                connection, row["id"], row["state"], state, at,
                detail=detail, event_type=f"{job}_interrupted",
            ):
                continue
            if job == "recovery" and row["action_id"] is not None:
                _finish_action(connection, row["action_id"], "failed", detail)
            count += 1
    return count
