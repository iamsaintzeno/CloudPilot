import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from backend import db
from backend.policy import propose_recovery
from backend.schemas import Diagnosis, EvidenceItem, Incident, Probe, RuntimeObservation, ServiceStatus


NOW = datetime(2026, 12, 28, 10, tzinfo=timezone.utc)
OBSERVED = NOW - timedelta(seconds=2)
PROBE_ID, EXIT_ID, DEPENDENCY_ID = (str(uuid4()) for _ in range(3))


def evidence(identifier, kind, message, *, service_id="demo-api", observed_at=OBSERVED):
    return EvidenceItem(
        id=identifier, kind=kind, service_id=service_id, message=message, observed_at=observed_at,
    )


@pytest.fixture
def incident():
    return Incident(
        id=str(uuid4()), service_id="demo-api", state="investigating",
        created_at=OBSERVED, updated_at=NOW,
        evidence=[
            evidence(PROBE_ID, "probe", "Probe reported connection_error"),
            evidence(EXIT_ID, "runtime", "container exited"),
            evidence(DEPENDENCY_ID, "dependency", "dependency healthy", service_id="demo-dependency"),
        ],
    )


@pytest.fixture
def diagnosis():
    return Diagnosis(
        suspected_cause="Demo API container stopped",
        evidence_ids=[PROBE_ID, EXIT_ID, DEPENDENCY_ID],
        certainty="supported",
        recommended_action="restart_demo_api",
        source="ollama",
        summary="The API probe failed. The container was observed exited.",
    )


@pytest.fixture
def facts():
    return {
        "api_status": ServiceStatus(
            id="demo-api", healthy=False, status_code=None, latency_ms=1,
            observed_at=OBSERVED, error_kind="connection_error", consecutive_failures=3,
        ),
        "dependency_status": ServiceStatus(
            id="demo-dependency", healthy=True, status_code=200, latency_ms=5,
            observed_at=OBSERVED, error_kind=None,
        ),
        "runtime": RuntimeObservation(
            service_id="demo-api", state="exited", observed_at=OBSERVED, logs=[],
        ),
        "collected_at": NOW,
        "snapshot_probe_error_kind": "connection_error",
        "now": NOW,
    }


def test_policy_generates_only_fixed_proposal_with_120_second_expiry(incident, diagnosis, facts):
    proposal = propose_recovery(incident, diagnosis, **facts)
    assert proposal.action == "restart_demo_api"
    assert proposal.target == "demo-api"
    assert str(UUID(proposal.id)) == proposal.id
    assert proposal.expires_at == NOW + timedelta(seconds=120)


def test_all_observations_may_be_exactly_six_seconds_old(incident, diagnosis, facts):
    boundary = NOW - timedelta(seconds=6)
    incident.evidence = [
        item.model_copy(update={"observed_at": boundary}) for item in incident.evidence
    ]
    incident.created_at = boundary
    for fact in ("api_status", "dependency_status", "runtime"):
        facts[fact] = facts[fact].model_copy(update={"observed_at": boundary})
    assert propose_recovery(incident, diagnosis, **facts) is not None


@pytest.mark.parametrize(
    ("fact", "updates"),
    [
        ("api_status", None),
        ("api_status", {"observed_at": None}),
        ("api_status", {"observed_at": NOW - timedelta(seconds=6, microseconds=1)}),
        ("api_status", {"observed_at": NOW + timedelta(microseconds=1)}),
        ("api_status", {"healthy": None}),
        ("api_status", {"healthy": True, "status_code": 200, "error_kind": None}),
        ("api_status", {"error_kind": "slow"}),
        ("api_status", {"status_code": 503, "error_kind": "http_error"}),
        ("api_status", {"status_code": 200}),
        ("api_status", {"consecutive_failures": 1}),
        ("dependency_status", None),
        ("dependency_status", {"observed_at": NOW - timedelta(seconds=7)}),
        ("dependency_status", {"observed_at": NOW + timedelta(seconds=1)}),
        ("dependency_status", {"healthy": None, "status_code": None}),
        ("dependency_status", {"healthy": False, "status_code": 503, "error_kind": "http_error"}),
        ("dependency_status", {"error_kind": "slow"}),
        ("runtime", None),
        ("runtime", {"observed_at": NOW - timedelta(seconds=7)}),
        ("runtime", {"observed_at": NOW + timedelta(seconds=1)}),
        ("runtime", {"observed_at": OBSERVED - timedelta(seconds=1)}),
        ("runtime", {"observed_at": NOW}),
        ("runtime", {"state": "running"}),
        ("runtime", {"state": "unknown"}),
    ],
)
def test_missing_stale_future_or_contradictory_current_facts_denied(incident, diagnosis, facts, fact, updates):
    facts[fact] = None if updates is None else facts[fact].model_copy(update=updates)
    assert propose_recovery(incident, diagnosis, **facts) is None


@pytest.mark.parametrize(
    "updates",
    [
        {"certainty": "unknown"},
        {"certainty": "uncertain"},
        {"source": "fallback"},
        {"recommended_action": "none"},
        {"recommended_action": "restart_dependency"},
        {"evidence_ids": [EXIT_ID, "fabricated"]},
        {"evidence_ids": [EXIT_ID, PROBE_ID, PROBE_ID]},
        {"evidence_ids": [PROBE_ID]},
        {"evidence_ids": [EXIT_ID]},
        {"evidence_ids": [EXIT_ID, DEPENDENCY_ID]},
    ],
)
def test_unsupported_diagnosis_and_bad_citations_denied(incident, diagnosis, facts, updates):
    diagnosis = diagnosis.model_copy(update=updates)
    assert propose_recovery(incident, diagnosis, **facts) is None


@pytest.mark.parametrize(
    ("index", "updates"),
    [
        (0, {"message": "Probe reported timeout"}),
        (0, {"kind": "log"}),
        (0, {"service_id": "demo-dependency"}),
        (0, {"observed_at": NOW - timedelta(seconds=6, microseconds=1)}),
        (1, {"message": "runtime unknown"}),
        (1, {"kind": "log"}),
        (1, {"observed_at": OBSERVED - timedelta(seconds=1)}),
        (1, {"observed_at": NOW + timedelta(seconds=1)}),
        (2, {"message": "dependency unknown"}),
        (2, {"observed_at": NOW - timedelta(seconds=7)}),
    ],
)
def test_snapshot_citations_must_be_fresh_and_match_trusted_facts(incident, diagnosis, facts, index, updates):
    incident.evidence[index] = incident.evidence[index].model_copy(update=updates)
    assert propose_recovery(incident, diagnosis, **facts) is None


@pytest.mark.parametrize(
    "conflict",
    [
        evidence("extra", "runtime", "container running"),
        evidence("extra", "probe", "Probe reported healthy"),
        evidence("extra", "dependency", "dependency unhealthy", service_id="demo-dependency"),
    ],
)
def test_uncited_contradictory_observations_also_block_proposals(incident, diagnosis, facts, conflict):
    incident.evidence.append(conflict)
    assert propose_recovery(incident, diagnosis, **facts) is None


@pytest.mark.parametrize("updates", [{"state": "needs_review"}, {"service_id": "demo-dependency"}])
def test_wrong_incident_state_or_target_denied(incident, diagnosis, facts, updates):
    assert propose_recovery(incident.model_copy(update=updates), diagnosis, **facts) is None


def test_newer_agreeing_runtime_preserves_a_valid_historical_citation(incident, diagnosis, facts):
    cited_exit = facts["runtime"]
    facts["runtime"] = cited_exit.model_copy(update={"observed_at": NOW})
    facts["api_status"] = facts["api_status"].model_copy(update={"observed_at": NOW})
    assert propose_recovery(
        incident, diagnosis, **facts, recent_runtime_observations=[cited_exit]
    ) is not None

    intervening = cited_exit.model_copy(update={"state": "running", "observed_at": NOW - timedelta(seconds=1)})
    assert propose_recovery(
        incident, diagnosis, **facts, recent_runtime_observations=[cited_exit, intervening]
    ) is None


def test_timeout_needs_independent_exit_corroboration(incident, diagnosis, facts):
    incident.evidence[0] = incident.evidence[0].model_copy(update={"message": "Probe reported timeout"})
    facts["api_status"] = facts["api_status"].model_copy(update={"error_kind": "timeout"})
    facts["snapshot_probe_error_kind"] = "timeout"
    assert propose_recovery(incident, diagnosis, **facts) is not None
    facts["runtime"] = None
    assert propose_recovery(incident, diagnosis, **facts) is None


@pytest.mark.parametrize("runtime_state", ["exited", "running"])
def test_database_completion_applies_policy_to_persisted_snapshot(
    tmp_path, incident, diagnosis, runtime_state, monkeypatch,
):
    monkeypatch.setattr(db, "_operation_time", lambda now: NOW if now is None else now)
    path = tmp_path / "policy.db"
    db.init_db(path)
    db.record_probe(path, Probe(
        service_id="demo-dependency", observed_at=OBSERVED, healthy=True,
        status_code=200, latency_ms=8, error_kind=None,
    ))
    db.save_runtime_observation(path, RuntimeObservation(
        service_id="demo-api", state="exited", observed_at=OBSERVED, logs=[],
    ))
    for offset in (-2, -1, 0):
        detected = db.record_probe(path, Probe(
            service_id="demo-api", observed_at=OBSERVED + timedelta(seconds=offset),
            healthy=False, status_code=None, latency_ms=1, error_kind="connection_error",
        ), evidence=incident.evidence)
    db.claim_investigation(path, detected.id, now=NOW)
    db.save_runtime_observation(path, RuntimeObservation(
        service_id="demo-api", state=runtime_state, observed_at=NOW, logs=[],
    ))

    saved = db.finish_investigation(path, detected.id, diagnosis, now=NOW, apply_recovery_policy=True)
    if runtime_state == "exited":
        assert saved.state == "awaiting_approval"
        assert saved.proposal.expires_at == NOW + timedelta(seconds=120)
    else:
        assert (saved.state, saved.proposal) == ("needs_review", None)
    assert db.get_incident_report(path, detected.id).incident == saved
    assert db.claim_recovery_action(path, now=NOW) is None


@pytest.mark.parametrize("delay", [8, 25])
@pytest.mark.parametrize(
    "case",
    ["continuing", "recovered", "refailed", "stale_runtime", "runtime_changed", "runtime_gap", "probe_gap"],
)
def test_delayed_investigation_requires_fresh_corroboration_of_same_episode(
    tmp_path, incident, diagnosis, delay, case, monkeypatch,
):
    path = tmp_path / "delayed.db"
    trigger = OBSERVED
    collected = trigger + timedelta(milliseconds=500)
    at = collected + timedelta(seconds=delay)
    monkeypatch.setattr(db, "_operation_time", lambda now: collected if now is None else now)
    db.init_db(path)

    def probe(service_id, observed_at, healthy, *, evidence=()):
        return db.record_probe(path, Probe(
            service_id=service_id, observed_at=observed_at, healthy=healthy,
            status_code=200 if healthy else None, latency_ms=5,
            error_kind=None if healthy else "connection_error",
        ), evidence=evidence)

    def observe(observed_at, state="exited"):
        db.save_runtime_observation(path, RuntimeObservation(
            service_id="demo-api", state=state, observed_at=observed_at, logs=[],
        ))

    original_exit = trigger + timedelta(milliseconds=250)
    incident.evidence[1] = incident.evidence[1].model_copy(update={"observed_at": original_exit})
    observe(original_exit)
    probe("demo-dependency", trigger, True)
    probe("demo-api", trigger - timedelta(seconds=4), False)
    probe("demo-api", trigger - timedelta(seconds=2), False)
    opened = probe("demo-api", trigger, False, evidence=incident.evidence)
    db.claim_investigation(path, opened.id, now=collected)
    for seconds in range(2, delay + 1, 2):
        sampled_at = trigger + timedelta(seconds=seconds)
        if case == "refailed" and seconds == 2:
            probe("demo-api", sampled_at - timedelta(seconds=1), True)
        if case != "probe_gap":
            probe("demo-api", sampled_at, False)
        if case not in {"stale_runtime", "runtime_gap"}:
            state = "running" if case == "runtime_changed" and seconds == 2 else "exited"
            observe(sampled_at, state)
    probe("demo-dependency", at, True)
    if case in {"recovered", "probe_gap"}:
        probe("demo-api", at, case == "recovered")
    if case == "runtime_gap":
        observe(at)

    result = db.finish_investigation(path, opened.id, diagnosis, now=at, apply_recovery_policy=True)
    assert result.state == ("awaiting_approval" if case == "continuing" else "needs_review")
    assert result.diagnosis == diagnosis
    assert result.evidence == incident.evidence
    public = db.get_incident_report(path, opened.id).model_dump(mode="json")["incident"]
    assert "snapshot_collected_at" not in public
    assert "failure_episode_started_at" not in public
    if case == "continuing":
        assert result.proposal.expires_at == at + timedelta(seconds=120)
    else:
        assert result.proposal is None


def test_old_citation_at_collection_stays_ineligible(incident, diagnosis, facts):
    collected_at = OBSERVED + timedelta(seconds=6, microseconds=1)
    facts["collected_at"] = facts["now"] = collected_at
    for fact in ("api_status", "dependency_status", "runtime"):
        facts[fact] = facts[fact].model_copy(update={"observed_at": collected_at})
    former_exit = RuntimeObservation(
        service_id="demo-api", state="exited", observed_at=OBSERVED, logs=[],
    )
    assert propose_recovery(
        incident, diagnosis, **facts, recent_runtime_observations=[former_exit],
    ) is None


def test_initialization_preserves_existing_snapshot_without_inventing_provenance(tmp_path, incident, diagnosis):
    path = tmp_path / "legacy.db"
    original_json = json.dumps([item.model_dump(mode="json") for item in incident.evidence])
    with closing(db.connect(path)) as connection, connection:
        connection.executescript(db._SCHEMA)
        connection.execute(
            """
            INSERT INTO incidents (id, service_id, state, created_at, updated_at, evidence_json)
            VALUES (?, 'demo-api', 'investigating', ?, ?, ?)
            """,
            (incident.id, OBSERVED.isoformat(), OBSERVED.isoformat(), original_json),
        )
    db.init_db(path)
    db.init_db(path)
    with closing(db.connect(path)) as connection:
        metadata = connection.execute(
            """
            SELECT snapshot_collected_at, failure_episode_started_at, snapshot_probe_error_kind, evidence_json
            FROM incidents WHERE id = ?
            """,
            (incident.id,),
        ).fetchone()
        assert tuple(metadata) == (None, None, None, original_json)
    saved = db.finish_investigation(path, incident.id, diagnosis, now=NOW, apply_recovery_policy=True)
    assert (saved.state, saved.proposal) == ("needs_review", None)
    assert saved.evidence == incident.evidence
