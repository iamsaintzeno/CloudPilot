import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest

from backend import db
from backend.db import (
    approve_action,
    claim_investigation,
    claim_recovery_action,
    connect,
    dismiss_proposal,
    finish_investigation,
    finish_recovery,
    get_incident,
    get_incident_report,
    init_db,
    mark_recovery_verifying,
    record_probe,
    resolve_interrupted_jobs,
    save_runtime_observation,
)
from backend.schemas import Diagnosis, EvidenceItem, Probe, Proposal, RuntimeObservation, Verification


NOW = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "cloudpilot.db"
    monkeypatch.setattr(db, "_operation_time", lambda now: NOW if now is None else now)
    init_db(path)
    return path


def create_incident(path, service_id="demo-api", *, evidence=(), at=NOW):
    for seconds in (-3, -2, -1):
        incident = record_probe(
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


def prepare_proposal(path):
    record_probe(path, Probe(
        service_id="demo-dependency", observed_at=NOW, healthy=True,
        status_code=200, latency_ms=2, error_kind=None,
    ))
    save_runtime_observation(path, RuntimeObservation(
        service_id="demo-api", state="exited", observed_at=NOW, logs=[],
    ))
    evidence = (
        EvidenceItem(
            id=str(uuid4()), kind="probe", service_id="demo-api",
            observed_at=NOW - timedelta(seconds=1), message="Connection refused",
        ),
        EvidenceItem(
            id=str(uuid4()), kind="runtime", service_id="demo-api",
            observed_at=NOW, message="Container exited",
        ),
    )
    incident = create_incident(path, evidence=evidence)
    assert claim_investigation(path, incident.id, now=NOW).state == "investigating"
    saved = finish_investigation(
        path, incident.id, diagnosis_for(incident), apply_recovery_policy=True, now=NOW
    )
    assert saved.state == "awaiting_approval"
    return saved, saved.proposal


def diagnosis_for(incident):
    return Diagnosis(
        suspected_cause="Demo API exited",
        evidence_ids=[item.id for item in incident.evidence],
        certainty="supported",
        recommended_action="restart_demo_api",
        source="stub",
        summary="Synthetic fixture diagnosis",
    )


def audit_types(path, incident_id):
    return [event.event_type for event in get_incident_report(path, incident_id).audit]


def action_row(path):
    with closing(connect(path)) as connection:
        return connection.execute("SELECT * FROM actions").fetchone()


def run_concurrently(*operations):
    start = Barrier(len(operations))

    def run(operation):
        start.wait(timeout=5)
        return operation()

    with ThreadPoolExecutor(max_workers=len(operations)) as executor:
        return list(executor.map(run, operations))


def test_investigation_can_be_claimed_once_and_evidence_remains_intact(db_path):
    incident = create_incident(db_path)
    assert get_incident(db_path, "missing") is None
    assert get_incident_report(db_path, "missing") is None
    assert claim_investigation(db_path, "missing", now=NOW) is None
    assert finish_investigation(db_path, incident.id, diagnosis_for(incident), now=NOW) is None

    def claim():
        return claim_investigation(db_path, incident.id, now=NOW)

    claims = [result for result in run_concurrently(claim, claim, claim) if result is not None]
    assert len(claims) == 1
    assert claims[0].evidence == incident.evidence
    saved = finish_investigation(db_path, incident.id, diagnosis_for(incident), now=NOW)
    assert saved.state == "needs_review"
    assert saved.proposal is None
    assert saved.evidence == incident.evidence
    assert claim_investigation(db_path, incident.id, now=NOW) is None
    assert audit_types(db_path, incident.id) == ["detected", "investigating", "needs_review"]


def test_healthy_service_finishes_in_review_with_an_explanation(db_path):
    incident = create_incident(db_path)
    claim_investigation(db_path, incident.id, now=NOW)
    record_probe(
        db_path,
        Probe(
            service_id="demo-api", observed_at=NOW, status_code=200,
            latency_ms=5, healthy=True, error_kind=None,
        ),
    )
    proposal = Proposal(
        id=str(uuid4()), action="restart_demo_api", target="demo-api",
        expires_at=NOW + timedelta(seconds=120),
    )
    saved = finish_investigation(
        db_path, incident.id, diagnosis_for(incident), proposal=proposal, now=NOW
    )
    assert (saved.state, saved.proposal) == ("needs_review", None)
    report = get_incident_report(db_path, incident.id)
    assert report.audit[-1].detail == "Service returned to health without a CloudPilot action"
    assert action_row(db_path) is None


def test_proposal_rejects_wrong_id_and_expires_at_deadline(db_path):
    incident, proposal = prepare_proposal(db_path)
    assert approve_action(db_path, incident.id, "wrong", now=NOW) is None
    assert dismiss_proposal(db_path, incident.id, proposal.id, reason="expired", now=NOW) is None
    assert approve_action(db_path, incident.id, proposal.id, now=proposal.expires_at) is None
    assert claim_recovery_action(db_path, now=NOW) is None
    saved = get_incident(db_path, incident.id)
    assert saved.state == "needs_review"
    assert action_row(db_path) is None
    assert audit_types(db_path, incident.id)[-1] == "expired"


def test_approved_action_expires_atomically_and_cannot_be_retried(db_path):
    incident, proposal = prepare_proposal(db_path)
    assert approve_action(db_path, incident.id, proposal.id, now=NOW).state == "approved"

    def poll():
        return claim_recovery_action(db_path, now=proposal.expires_at)

    assert run_concurrently(poll, poll, poll) == [None, None, None]
    action = action_row(db_path)
    assert (action["status"], action["claimed_at"]) == ("expired", None)
    assert json.loads(action["result_json"])["outcome"] == "expired"
    assert get_incident(db_path, incident.id).state == "needs_review"
    assert audit_types(db_path, incident.id)[-2:] == ["approved", "approved_action_expired"]
    assert claim_recovery_action(db_path, now=NOW) is None
    assert approve_action(db_path, incident.id, proposal.id, now=NOW) is None


def test_concurrent_claim_and_expiry_have_one_winner(db_path):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)

    def claim_before_expiry():
        return claim_recovery_action(db_path, now=proposal.expires_at - timedelta(microseconds=1))

    def expire_at_deadline():
        return claim_recovery_action(db_path, now=proposal.expires_at)

    claim, expired_poll = run_concurrently(claim_before_expiry, expire_at_deadline)
    assert expired_poll is None
    saved = get_incident(db_path, incident.id)
    if claim is None:
        assert (saved.state, action_row(db_path)["status"]) == ("needs_review", "expired")
        assert audit_types(db_path, incident.id)[-2:] == ["approved", "approved_action_expired"]
    else:
        assert (saved.state, action_row(db_path)["status"]) == ("recovering", "claimed")
        assert audit_types(db_path, incident.id)[-2:] == ["approved", "recovering"]
    assert expire_at_deadline() is None
    assert get_incident(db_path, incident.id) == saved


def test_expiry_rolls_back_when_audit_cannot_be_saved(db_path):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER fail_expiry_audit BEFORE INSERT ON audit_events
            WHEN NEW.event_type = 'approved_action_expired'
            BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        claim_recovery_action(db_path, now=proposal.expires_at)
    assert (get_incident(db_path, incident.id).state, action_row(db_path)["status"]) == (
        "approved", "approved",
    )
    assert audit_types(db_path, incident.id)[-1] == "approved"


def test_legacy_approval_is_ineligible_and_still_expires(db_path):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            "UPDATE incidents SET snapshot_collected_at = NULL WHERE id = ?", (incident.id,)
        )
    assert claim_recovery_action(db_path, now=NOW) is None
    assert get_incident(db_path, incident.id).state == "approved"
    assert claim_recovery_action(db_path, now=proposal.expires_at) is None
    assert get_incident(db_path, incident.id).state == "needs_review"
    assert action_row(db_path)["status"] == "expired"


def test_approval_and_rejection_cannot_both_win(db_path):
    incident, proposal = prepare_proposal(db_path)

    def approve():
        return approve_action(db_path, incident.id, proposal.id, now=NOW)

    def reject():
        return dismiss_proposal(db_path, incident.id, proposal.id, reason="rejected", now=NOW)

    winners = [result for result in run_concurrently(approve, approve, reject) if result is not None]
    assert len(winners) == 1
    if winners[0].state == "approved":
        assert action_row(db_path)["id"] == proposal.id
        assert audit_types(db_path, incident.id)[-1] == "approved"
    else:
        assert winners[0].state == "needs_review"
        assert action_row(db_path) is None
        assert audit_types(db_path, incident.id)[-1] == "rejected"


def test_recovery_claim_is_unique_and_verified_result_persists(db_path):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    assert mark_recovery_verifying(db_path, proposal.id, now=NOW) is None

    def claim():
        return claim_recovery_action(db_path, now=NOW)

    claims = [result for result in run_concurrently(claim, claim, claim) if result is not None]
    assert len(claims) == 1
    assert (claims[0].id, claims[0].target, claims[0].expires_at) == (
        proposal.id, "demo-api", proposal.expires_at,
    )
    result = Verification(healthy=True, checks=3, checked_at=NOW, detail="Healthy probes")
    assert finish_recovery(db_path, proposal.id, verification=result, now=NOW) is None
    assert mark_recovery_verifying(db_path, proposal.id, now=NOW).state == "verifying"
    too_few = result.model_copy(update={"checks": 2})
    assert finish_recovery(db_path, proposal.id, verification=too_few, now=NOW) is None
    assert finish_recovery(db_path, proposal.id, verification=result, now=NOW).state == "recovered"
    assert finish_recovery(db_path, proposal.id, verification=result, now=NOW) is None

    init_db(db_path)
    report = get_incident_report(db_path, incident.id)
    assert report.incident.verification == result
    assert [event.event_type for event in report.audit] == [
        "detected", "investigating", "awaiting_approval", "approved", "recovering",
        "verifying", "recovered",
    ]
    assert report.audit[3].detail == "Human approval received"
    assert action_row(db_path)["status"] == "succeeded"


@pytest.mark.parametrize("job_state", ["recovering", "verifying"])
def test_recovery_failure_and_verification_failure_are_terminal(db_path, job_state):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    claim_recovery_action(db_path, now=NOW)
    result = None
    if job_state == "verifying":
        mark_recovery_verifying(db_path, proposal.id, now=NOW)
        result = Verification(healthy=False, checks=2, checked_at=NOW, detail="Unhealthy probe")
    saved = finish_recovery(db_path, proposal.id, verification=result, now=NOW)
    assert (saved.state, saved.verification) == ("failed", result)
    assert get_incident(db_path, incident.id) == saved
    assert action_row(db_path)["status"] == "failed"
    assert claim_recovery_action(db_path, now=NOW) is None


@pytest.mark.parametrize("stage", ["approval", "claim"])
def test_audit_failure_rolls_back_entire_transition(db_path, stage):
    incident, proposal = prepare_proposal(db_path)
    if stage == "claim":
        approve_action(db_path, incident.id, proposal.id, now=NOW)

    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER fail_audit BEFORE INSERT ON audit_events
            BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        if stage == "approval":
            approve_action(db_path, incident.id, proposal.id, now=NOW)
        else:
            claim_recovery_action(db_path, now=NOW)
    if stage == "approval":
        assert get_incident(db_path, incident.id).state == "awaiting_approval"
        assert action_row(db_path) is None
    else:
        assert get_incident(db_path, incident.id).state == "approved"
        assert action_row(db_path)["status"] == "approved"
        assert action_row(db_path)["claimed_at"] is None


def test_action_insert_failure_rolls_back_approval_and_audit(db_path):
    incident, proposal = prepare_proposal(db_path)
    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER fail_action BEFORE INSERT ON actions
            BEGIN SELECT RAISE(ABORT, 'queue unavailable'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="queue unavailable"):
        approve_action(db_path, incident.id, proposal.id, now=NOW)
    assert get_incident(db_path, incident.id).state == "awaiting_approval"
    assert audit_types(db_path, incident.id)[-1] == "awaiting_approval"
    assert action_row(db_path) is None


@pytest.mark.parametrize("job_state", ["recovering", "verifying"])
def test_worker_restart_fails_only_inflight_recovery_without_replay(db_path, job_state):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    claim_recovery_action(db_path, now=NOW)
    if job_state == "verifying":
        mark_recovery_verifying(db_path, proposal.id, now=NOW)
    restart_at = NOW + timedelta(seconds=4)
    dependency_incident = create_incident(db_path, "demo-dependency", at=restart_at)
    claim_investigation(db_path, dependency_incident.id, now=restart_at)

    init_db(db_path)
    assert get_incident(db_path, incident.id).state == job_state
    assert resolve_interrupted_jobs(db_path, job="recovery", now=restart_at) == 1
    assert resolve_interrupted_jobs(db_path, job="recovery", now=restart_at) == 0
    assert get_incident(db_path, incident.id).state == "failed"
    assert get_incident(db_path, dependency_incident.id).state == "investigating"
    action = action_row(db_path)
    assert action["status"] == "failed"
    assert action["claimed_at"] is not None
    assert json.loads(action["result_json"])["outcome"] == "failed"
    assert audit_types(db_path, incident.id)[-1] == "recovery_interrupted"
    assert claim_recovery_action(db_path, now=NOW) is None
    assert mark_recovery_verifying(db_path, proposal.id, now=NOW) is None

    assert resolve_interrupted_jobs(db_path, job="investigation", now=restart_at) == 1
    assert resolve_interrupted_jobs(db_path, job="investigation", now=restart_at) == 0
    assert get_incident(db_path, dependency_incident.id).state == "needs_review"
    assert audit_types(db_path, dependency_incident.id)[-1] == "investigation_interrupted"


def test_startup_preserves_approved_unclaimed_action(db_path):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    init_db(db_path)
    assert resolve_interrupted_jobs(db_path, job="recovery", now=NOW) == 0
    assert get_incident(db_path, incident.id).state == "approved"
    assert claim_recovery_action(db_path, now=NOW).id == proposal.id


def test_interrupted_cleanup_rolls_back_if_action_failure_cannot_be_saved(db_path):
    incident, proposal = prepare_proposal(db_path)
    approve_action(db_path, incident.id, proposal.id, now=NOW)
    claim_recovery_action(db_path, now=NOW)

    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER fail_terminal_action BEFORE UPDATE ON actions
            WHEN NEW.status = 'failed'
            BEGIN SELECT RAISE(ABORT, 'action result unavailable'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="action result unavailable"):
        resolve_interrupted_jobs(db_path, job="recovery", now=NOW)
    assert get_incident(db_path, incident.id).state == "recovering"
    assert action_row(db_path)["status"] == "claimed"
    assert audit_types(db_path, incident.id)[-1] == "recovering"
    assert claim_recovery_action(db_path, now=NOW) is None

    with closing(connect(db_path)) as connection, connection:
        connection.execute("DROP TRIGGER fail_terminal_action")
    assert resolve_interrupted_jobs(db_path, job="recovery", now=NOW) == 1
    assert get_incident(db_path, incident.id).state == "failed"
    assert action_row(db_path)["status"] == "failed"
