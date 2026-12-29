import asyncio
import json
import logging
import sqlite3
import sys
from contextlib import closing, suppress
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from backend import db, executor, verification
from backend.diagnosis import diagnose
from backend.policy import FRESHNESS
from backend.schemas import EvidenceItem, Probe, RuntimeObservation


CONTAINER = "a" * 64
NOW = datetime(2026, 12, 29, 9, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def block_real_docker(monkeypatch):
    launch = asyncio.create_subprocess_exec

    async def guarded(*argv, **kwargs):
        if argv[0] == "docker":
            pytest.fail("A unit test attempted to run Docker")
        return await launch(*argv, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", guarded)

    async def deny_unmocked_verification(*args, **kwargs):
        pytest.fail("A unit test attempted to send an unmocked verification request")

    monkeypatch.setattr(executor, "verify_recovery", deny_unmocked_verification)


def docker_state(**overrides):
    return json.dumps({
        "id": CONTAINER,
        "project": "cloudpilot-demo",
        "service": "demo-api",
        "working_dir": str(executor.REPO_ROOT),
        "config_files": str(executor.REPO_ROOT / "compose.yaml"),
        "oneoff": "False",
        "status": "running",
        "running": True,
        "paused": False,
        "restarting": False,
        "dead": False,
        **overrides,
    }).encode()


@pytest.fixture
def mock_docker(monkeypatch):
    def install(*results):
        responses = iter(results)
        calls = []

        async def read(argv, deadline, *, include_stderr=False):
            calls.append((argv, deadline, include_stderr))
            return next(responses)

        monkeypatch.setattr(executor, "_read_docker", read)
        return calls

    return install


@pytest.mark.parametrize(("status", "running"), [("running", True), ("exited", False)])
def test_uses_only_fixed_read_commands_and_publishes_trusted_observation(tmp_path, mock_docker, status, running):
    path = tmp_path / "executor.db"
    db.init_db(path)
    calls = mock_docker(
        f"{CONTAINER}\r\n".encode(),
        docker_state(status=status, running=running),
        b'INFO: Started server process [1]\nINFO: 127.0.0.1:39021 - "GET /health HTTP/1.1" 503 Service Unavailable\n',
    )
    started = datetime.now(timezone.utc)
    observation = asyncio.run(executor.observe_once(path))
    assert observation.service_id == "demo-api"
    assert observation.state == status
    assert observation.logs == ["Started server process", "GET /health 503"]
    assert timedelta(0) <= observation.observed_at - started <= FRESHNESS
    assert db.get_latest_runtime_observation(path, "demo-api") == observation
    assert calls == [
        (
            (
                "docker", "--context", "default", "compose", "--project-directory", str(executor.REPO_ROOT),
                "-f", str(executor.REPO_ROOT / "compose.yaml"), "-p", "cloudpilot-demo",
                "ps", "--all", "--quiet", "--no-trunc", "demo-api",
            ),
            calls[0][1], False,
        ),
        (
            (
                "docker", "--context", "default", "inspect", "--type", "container", "--format",
                executor._INSPECT_FORMAT, CONTAINER,
            ),
            calls[0][1], False,
        ),
        (
            ("docker", "--context", "default", "container", "logs", "--tail", "8", "--since", "6s", CONTAINER),
            calls[0][1], True,
        ),
    ]
    assert ".Config.Env" not in calls[1][0][-2]


@pytest.mark.parametrize("output", [
    None, b"", b"no such service", b"--all", b"a" * 12,
    (CONTAINER + "\n" + "b" * 64).encode(),
])
def test_missing_or_ambiguous_discovery_is_unknown(mock_docker, output):
    calls = mock_docker(output)
    observation = asyncio.run(executor.inspect_runtime())
    assert (observation.state, observation.logs) == ("unknown", [])
    assert len(calls) == 1


@pytest.mark.parametrize("inspected", [
    None, b"{", b"[]",
    docker_state(id="b" * 64),
    docker_state(project="someone-else"),
    docker_state(service="demo-dependency"),
    docker_state(working_dir="different-checkout"),
    docker_state(config_files=None),
    docker_state(config_files=str(executor.REPO_ROOT / "compose.yaml") + ",override.yml"),
    docker_state(oneoff="True"),
    docker_state(oneoff=None),
    docker_state(status="restarting"),
    docker_state(status="paused", paused=True),
    docker_state(status="dead", dead=True, running=False),
    docker_state(status="created", running=False),
    docker_state(status="exited", running=True),
    docker_state(status="running", running="true"),
    docker_state(paused=None),
])
def test_identity_mismatch_and_ambiguous_state_never_read_logs(mock_docker, inspected):
    calls = mock_docker(CONTAINER.encode(), inspected)
    observation = asyncio.run(executor.inspect_runtime())
    assert (observation.state, observation.logs) == ("unknown", [])
    assert len(calls) == 2


def test_unavailable_logs_do_not_invalidate_trusted_state(mock_docker):
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False), None)
    observation = asyncio.run(executor.inspect_runtime())
    assert (observation.state, observation.logs) == ("exited", [])


def test_log_sanitizer_drops_unstructured_content_and_caps_tail(mock_docker):
    output = (
        b"INFO: Waiting for application startup.\n" * 12 +
        b'INFO: 127.0.0.1:456 - "GET /health?token=SENSITIVE HTTP/1.1" 200 OK\n'
        b'authorization=Bearer SENSITIVE\n'
        b'INFO: Shutting down password=SENSITIVE\n'
        b'INFO: 127.0.0.1:457 - "GET /health HTTP/1.1" 200 OK\n'
    )
    mock_docker(CONTAINER.encode(), docker_state(), output)
    logs = asyncio.run(executor.inspect_runtime()).logs
    assert logs == ["Waiting for application startup."] * 4 + ["GET /health 200"]
    assert "SENSITIVE" not in str(logs)
    assert "127.0.0.1" not in str(logs)


def test_missing_docker_publishes_unknown_without_reusing_prior_exit(tmp_path, monkeypatch):
    path = tmp_path / "executor.db"
    db.init_db(path)
    prior = executor.RuntimeObservation(
        service_id="demo-api", state="exited",
        observed_at=datetime.now(timezone.utc) - timedelta(seconds=1), logs=[],
    )
    db.save_runtime_observation(path, prior)

    async def missing(*args, **kwargs):
        raise FileNotFoundError("Docker CLI unavailable")

    monkeypatch.setattr(executor.asyncio, "create_subprocess_exec", missing)
    observation = asyncio.run(executor.observe_once(path))
    assert observation.state == "unknown"
    assert observation.observed_at > prior.observed_at
    assert db.get_latest_runtime_observation(path, "demo-api") == observation


def test_command_timeout_and_oversized_output_are_discarded():
    stalled = (sys.executable, "-c", "import time; time.sleep(30)")
    noisy = (sys.executable, "-c", "print('a' * 50000)")
    assert asyncio.run(executor._read_docker(stalled, monotonic() + 0.3)) is None
    assert asyncio.run(executor._read_docker(noisy, monotonic() + 2.0)) is None


def test_ignores_remote_docker_overrides_and_uses_repo_cwd(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.invalid:2375")
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    called = False

    async def denied(*argv, **kwargs):
        nonlocal called
        called = True
        assert argv[:3] == ("docker", "--context", "default")
        assert kwargs["cwd"] == executor.REPO_ROOT
        assert "DOCKER_HOST" not in kwargs["env"] and "DOCKER_CONTEXT" not in kwargs["env"]
        raise PermissionError("Docker daemon unavailable")

    monkeypatch.setattr(executor.asyncio, "create_subprocess_exec", denied)
    assert asyncio.run(executor.inspect_runtime()).state == "unknown"
    assert called


def save_probe(path, service, at, *, healthy, error_kind="connection_error", evidence=()):
    return db.record_probe(
        path,
        Probe(
            service_id=service, observed_at=at, healthy=healthy, latency_ms=5,
            status_code=200 if healthy else None, error_kind=None if healthy else error_kind,
        ),
        evidence=evidence,
    )


def save_runtime(path, at, state="exited"):
    db.save_runtime_observation(path, RuntimeObservation(
        service_id="demo-api", state=state, observed_at=at, logs=[],
    ))


@pytest.fixture
def approved_recovery(tmp_path, monkeypatch):
    path = tmp_path / "recovery.db"
    clock = [NOW]
    monkeypatch.setattr(db, "_operation_time", lambda now: clock[0] if now is None else now)
    monkeypatch.setattr(executor, "_utc_now", lambda: clock[0])
    db.init_db(path)
    save_probe(path, "demo-dependency", NOW, healthy=True)
    save_runtime(path, NOW)
    for seconds in (4, 2):
        save_probe(path, "demo-api", NOW - timedelta(seconds=seconds), healthy=False, error_kind="timeout")
    evidence = (
        EvidenceItem(
            id=str(uuid4()), kind="probe", service_id="demo-api",
            message="Probe reported timeout", observed_at=NOW,
        ),
        EvidenceItem(
            id=str(uuid4()), kind="runtime", service_id="demo-api",
            message="Container exited", observed_at=NOW,
        ),
        EvidenceItem(
            id=str(uuid4()), kind="dependency", service_id="demo-dependency",
            message="Dependency healthy", observed_at=NOW,
        ),
    )
    opened = save_probe(path, "demo-api", NOW, healthy=False, error_kind="timeout", evidence=evidence)
    db.claim_investigation(path, opened.id)
    diagnosis = diagnose(evidence)
    waiting = db.finish_investigation(path, opened.id, diagnosis, apply_recovery_policy=True)
    assert waiting.state == "awaiting_approval"
    approved = db.approve_action(path, waiting.id, waiting.proposal.id)
    assert approved.state == "approved"
    return path, approved, clock


def execution_report(path, incident):
    report = db.get_incident_report(path, incident.id)
    with closing(db.connect(path)) as connection:
        action = connection.execute("SELECT * FROM actions WHERE incident_id = ?", (incident.id,)).fetchone()
    return report, action


@pytest.fixture
def mock_restart(monkeypatch):
    def install(*, failure=None):
        calls = []

        async def run(argv, deadline, *, include_stderr=False):
            calls.append((argv, deadline))
            if failure is not None:
                raise failure
            return b""

        monkeypatch.setattr(executor, "_run_docker", run)
        return calls

    return install


@pytest.fixture
def stop_at_verifying(monkeypatch):
    async def handoff_only(db_path, action_id, restarted_at, deadline):
        pass

    monkeypatch.setattr(executor, "_verify_claim", handoff_only)


def test_authorized_timeout_incident_restarts_once_and_enters_verifying(
    approved_recovery, mock_docker, monkeypatch, stop_at_verifying,
):
    path, incident, _ = approved_recovery
    claim = db.claim_recovery_action(path)
    calls = mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False))
    commands = []

    async def restart(argv, deadline, *, include_stderr=False):
        commands.append(argv)
        assert 0 < deadline - monotonic() <= 15
        with closing(db.connect(path)) as connection, connection:
            connection.execute("PRAGMA busy_timeout = 0")
            connection.execute("BEGIN IMMEDIATE")
            assert connection.execute(
                "SELECT count(*) FROM audit_events WHERE event_type = 'restart_attempt_started'"
            ).fetchone()[0] == 1
        return b""

    monkeypatch.setattr(executor, "_run_docker", restart)
    asyncio.run(executor._execute_claim(path, claim))
    assert len(calls) == 2
    assert commands == [(
        "docker", "--context", "default", "compose", "--project-directory", str(executor.REPO_ROOT),
        "-f", str(executor.REPO_ROOT / "compose.yaml"), "-p", "cloudpilot-demo",
        "restart", "--no-deps", "demo-api",
    )]
    report, action = execution_report(path, incident)
    assert report.incident.state == "verifying"
    assert report.incident.verification is None
    assert action["status"] == "claimed"
    assert [entry.event_type for entry in report.audit][-2:] == [
        "restart_attempt_started", "verifying",
    ]
    assert db.claim_recovery_action(path) is None


@pytest.mark.parametrize("invalid", [{"type": "exec"}, {"target": "demo-dependency"}])
def test_invalid_claim_fails_without_invoking_docker(approved_recovery, mock_docker, mock_restart, invalid):
    path, incident, _ = approved_recovery
    claim = replace(db.claim_recovery_action(path), **invalid)
    reads = mock_docker()
    restarts = mock_restart()
    asyncio.run(executor._execute_claim(path, claim))
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    assert "does not match" in report.audit[-1].detail
    assert reads == restarts == []


def test_expired_action_cannot_be_claimed_or_restarted(approved_recovery, mock_restart):
    path, incident, clock = approved_recovery
    clock[0] = incident.proposal.expires_at
    commands = mock_restart()
    assert db.claim_recovery_action(path) is None
    report, action = execution_report(path, incident)
    assert (report.incident.state, action["status"]) == ("needs_review", "expired")
    assert report.audit[-1].event_type == "approved_action_expired"
    assert commands == []


def test_expiry_during_live_inspection_blocks_the_final_preflight(approved_recovery, monkeypatch, mock_restart):
    path, incident, clock = approved_recovery
    claim = db.claim_recovery_action(path)

    async def inspect(*, include_logs):
        assert include_logs is False
        clock[0] = claim.expires_at
        return RuntimeObservation(service_id="demo-api", state="exited", observed_at=clock[0], logs=[])

    monkeypatch.setattr(executor, "inspect_runtime", inspect)
    commands = mock_restart()
    asyncio.run(executor._execute_claim(path, claim))
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    assert report.audit[-1].detail == "Recovery approval expired before execution"
    assert commands == []


def test_dependency_change_during_live_inspection_blocks_the_final_preflight(
    approved_recovery, monkeypatch, mock_restart,
):
    path, incident, clock = approved_recovery
    claim = db.claim_recovery_action(path)

    async def inspect(*, include_logs):
        clock[0] = NOW + timedelta(seconds=1)
        await asyncio.to_thread(save_probe, path, "demo-dependency", clock[0], healthy=False)
        return RuntimeObservation(service_id="demo-api", state="exited", observed_at=clock[0], logs=[])

    monkeypatch.setattr(executor, "inspect_runtime", inspect)
    commands = mock_restart()
    asyncio.run(executor._execute_claim(path, claim))
    report, _ = execution_report(path, incident)
    assert report.incident.state == "failed"
    assert "Current observations" in report.audit[-1].detail
    assert commands == []


@pytest.mark.parametrize("condition", [
    "api_stale", "dependency_stale", "runtime_stale", "dependency_failed", "api_recovered",
    "new_failure_episode", "runtime_interrupted",
])
def test_current_corroboration_must_remain_valid(approved_recovery, mock_docker, mock_restart, condition):
    path, incident, clock = approved_recovery
    claim = db.claim_recovery_action(path)
    if condition == "new_failure_episode":
        save_probe(path, "demo-api", NOW + timedelta(seconds=1), healthy=True)
    if condition == "runtime_interrupted":
        save_runtime(path, NOW + timedelta(seconds=1), "unknown")
    for seconds in (2, 4, 6, 8):
        now = NOW + timedelta(seconds=seconds)
        if condition != "api_stale":
            save_probe(path, "demo-api", now, healthy=condition == "api_recovered", error_kind="timeout")
        if condition != "dependency_stale":
            save_probe(path, "demo-dependency", now, healthy=condition != "dependency_failed")
        if condition != "runtime_stale":
            save_runtime(path, now)
    clock[0] = now
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False))
    commands = mock_restart()
    asyncio.run(executor._execute_claim(path, claim))
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    assert "Current observations" in report.audit[-1].detail
    assert commands == []


@pytest.mark.parametrize("inspection", [
    None, docker_state(), docker_state(status="exited", running=False, project="other-project"),
    docker_state(status="exited", running=False, service="demo-dependency"),
])
def test_preflight_requires_a_live_exited_container_from_this_project(
    approved_recovery, mock_docker, mock_restart, inspection,
):
    path, incident, _ = approved_recovery
    claim = db.claim_recovery_action(path)
    mock_docker(CONTAINER.encode(), inspection)
    commands = mock_restart()
    asyncio.run(executor._execute_claim(path, claim))
    report, _ = execution_report(path, incident)
    assert report.incident.state == "failed"
    assert "Live Docker inspection" in report.audit[-1].detail
    assert commands == []


@pytest.mark.parametrize(("failure", "message"), [
    (TimeoutError(), "timed out"),
    (executor._DockerCommandFailed(), "ambiguous"),
    (FileNotFoundError(), "ambiguous"),
])
def test_uncertain_restart_fails_and_is_never_retried(
    approved_recovery, mock_docker, mock_restart, failure, message,
):
    path, incident, _ = approved_recovery
    claim = db.claim_recovery_action(path)
    exited = docker_state(status="exited", running=False)
    mock_docker(CONTAINER.encode(), exited, CONTAINER.encode(), exited)
    commands = mock_restart(failure=failure)
    asyncio.run(executor._execute_claim(path, claim))
    asyncio.run(executor._execute_claim(path, claim))
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    assert message in report.audit[-1].detail
    assert "manual review required" in report.audit[-1].detail
    assert len(commands) == 1
    assert db.claim_recovery_action(path) is None


def test_concurrent_workers_cannot_start_same_claim_twice(
    approved_recovery, monkeypatch, mock_restart, stop_at_verifying,
):
    path, incident, _ = approved_recovery

    async def inspect(*, include_logs):
        return RuntimeObservation(service_id="demo-api", state="exited", observed_at=NOW, logs=[])

    monkeypatch.setattr(executor, "inspect_runtime", inspect)
    commands = mock_restart()

    async def race():
        first, second = await asyncio.gather(
            asyncio.to_thread(db.claim_recovery_action, path),
            asyncio.to_thread(db.claim_recovery_action, path),
        )
        claims = [claim for claim in (first, second) if claim is not None]
        assert len(claims) == 1
        await asyncio.gather(*(executor._execute_claim(path, claims[0]) for _ in range(4)))

    asyncio.run(race())
    report, _ = execution_report(path, incident)
    assert len(commands) == 1
    assert sum(event.event_type == "restart_attempt_started" for event in report.audit) == 1
    assert report.incident.state == "verifying"


def test_startup_reconciles_interrupted_execution_without_replay(
    approved_recovery, monkeypatch, mock_restart,
):
    path, incident, _ = approved_recovery
    claim = db.claim_recovery_action(path)
    live = RuntimeObservation(service_id="demo-api", state="exited", observed_at=NOW, logs=[])
    assert db.begin_recovery_execution(path, claim, live)
    commands = mock_restart()
    monkeypatch.setattr(executor, "load_settings", lambda: SimpleNamespace(db_path=path))

    async def worker(db_path):
        assert db.get_incident(db_path, incident.id).state == "failed"
        assert db.claim_recovery_action(db_path) is None
        assert not db.begin_recovery_execution(db_path, claim, live)

    monkeypatch.setattr(executor, "_run_worker", worker)
    executor.main()
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    assert report.audit[-1].event_type == "recovery_interrupted"
    assert commands == []


def test_worker_lock_prevents_a_second_instance(approved_recovery):
    path, _, _ = approved_recovery
    with executor._worker_lock(path):
        with pytest.raises(RuntimeError, match="exclusive recovery worker lock"):
            with executor._worker_lock(path):
                pytest.fail("A second worker acquired the active lock")
    with executor._worker_lock(path):
        pass


def test_runtime_observations_continue_while_restart_is_pending(
    approved_recovery, monkeypatch, stop_at_verifying,
):
    path, incident, clock = approved_recovery
    monkeypatch.setattr(executor, "POLL_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(executor, "_ACTION_POLL_INTERVAL_SECONDS", 0.02)

    async def inspect(*, include_logs=True):
        return RuntimeObservation(service_id="demo-api", state="exited", observed_at=clock[0], logs=[])

    async def exercise():
        started = asyncio.Event()
        finish = asyncio.Event()

        async def restart(argv, deadline, *, include_stderr=False):
            started.set()
            await finish.wait()
            return b""

        monkeypatch.setattr(executor, "_run_docker", restart)
        task = asyncio.create_task(executor._run_worker(path))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            clock[0] = NOW + timedelta(seconds=1)
            async with asyncio.timeout(5):
                while db.get_latest_runtime_observation(path, "demo-api").observed_at != clock[0]:
                    await asyncio.sleep(0.01)
            assert not finish.is_set()
            assert db.get_incident(path, incident.id).state == "recovering"
            finish.set()
            async with asyncio.timeout(5):
                while db.get_incident(path, incident.id).state != "verifying":
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    monkeypatch.setattr(executor, "inspect_runtime", inspect)
    asyncio.run(exercise())


def use_verification_http(monkeypatch, clock, handler, *, interval=0):
    def advance_utc():
        clock[0] += timedelta(microseconds=1)
        return clock[0]

    monkeypatch.setattr(verification, "_utc_now", advance_utc)
    monkeypatch.setattr(verification, "_ROUND_INTERVAL_SECONDS", interval)
    monkeypatch.setattr(
        executor, "verify_recovery",
        partial(verification.verify_recovery, transport=httpx.MockTransport(handler)),
    )


def test_successful_restart_verifies_once_and_persists_without_monitor_writes(
    approved_recovery, mock_docker, mock_restart, monkeypatch, caplog,
):
    path, incident, clock = approved_recovery
    health_calls = []
    prior_services = db.list_service_statuses(path)

    def healthy(request):
        assert db.get_incident(path, incident.id).state == "verifying"
        health_calls.append(str(request.url))
        return httpx.Response(200, text="private-body", headers={"X-Demo-Token": "private-header"})

    use_verification_http(monkeypatch, clock, healthy)
    docker_state_only = (CONTAINER.encode(), docker_state(status="exited", running=False))
    mock_docker(*docker_state_only, *docker_state_only)
    restarts = mock_restart()
    claim = db.claim_recovery_action(path)
    with caplog.at_level(logging.INFO, logger="backend.executor"):
        asyncio.run(executor._execute_claim(path, claim))
        asyncio.run(executor._execute_claim(path, claim))
    report, action = execution_report(path, incident)
    assert report.incident.state == "recovered"
    result = report.incident.verification
    assert result.healthy is True and result.checks == 3
    assert NOW < result.checked_at and result.checked_at.utcoffset() == timedelta(0)
    assert action["status"] == "succeeded"
    assert sorted(health_calls) == sorted(list(verification.SERVICE_URLS.values()) * 3)
    assert [event.event_type for event in report.audit][-3:] == [
        "restart_attempt_started", "verifying", "recovered",
    ]
    assert db.list_service_statuses(path) == prior_services
    assert db.finish_recovery(path, claim.id, verification=result) is None
    assert db.get_incident_report(path, incident.id) == report
    assert db.claim_recovery_action(path) is None
    assert len(restarts) == 1
    events = [json.loads(record.getMessage()) for record in caplog.records]
    assert [event["event"] for event in events] == ["verification_round"] * 3 + ["verification_finished"]
    assert all(event["action_id"] == claim.id for event in events)
    assert "private-body" not in caplog.text
    assert "private-header" not in caplog.text
    assert "X-Demo-Token" not in caplog.text
    assert events[-1]["outcome"] == "recovered"
    assert events[-1]["failure_reason"] is None
    assert events[-1]["elapsed_ms"] >= 0
    assert datetime.fromisoformat(events[-1]["timestamp"]).utcoffset() == timedelta(0)


def test_unhealthy_dependency_times_out_and_persists_failed_verification(
    approved_recovery, mock_docker, mock_restart, monkeypatch, caplog,
):
    path, incident, clock = approved_recovery

    def health(request):
        status = 503 if str(request.url) == verification.SERVICE_URLS["demo-dependency"] else 200
        return httpx.Response(status)

    monkeypatch.setattr(executor, "VERIFICATION_TIMEOUT_SECONDS", 0.35)
    use_verification_http(monkeypatch, clock, health, interval=0.02)
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False))
    restarts = mock_restart()
    with caplog.at_level(logging.INFO, logger="backend.executor"):
        asyncio.run(executor._execute_claim(path, db.claim_recovery_action(path)))
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    result = report.incident.verification
    assert result.healthy is False and result.checks == 0
    assert "timed out" in result.detail and "demo-dependency" in result.detail
    assert report.audit[-1].event_type == "failed"
    assert db.claim_recovery_action(path) is None
    assert len(restarts) == 1
    outcome = json.loads(caplog.records[-1].getMessage())
    assert outcome["event"] == "verification_finished"
    assert outcome["outcome"] == "failed"
    assert outcome["failure_reason"] == "Verification timed out"
    assert outcome["elapsed_ms"] >= 0


def test_verification_requires_committed_verifying_state(
    approved_recovery, mock_docker, mock_restart,
):
    path, incident, _ = approved_recovery
    with closing(db.connect(path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER reject_verifying BEFORE INSERT ON audit_events
            WHEN NEW.event_type = 'verifying'
            BEGIN SELECT RAISE(ABORT, 'cannot write verifying'); END
            """
        )
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False))
    restarts = mock_restart()
    with pytest.raises(sqlite3.IntegrityError, match="cannot write verifying"):
        asyncio.run(executor._execute_claim(path, db.claim_recovery_action(path)))
    report, action = execution_report(path, incident)
    assert (report.incident.state, action["status"]) == ("recovering", "claimed")
    assert report.incident.verification is None
    assert db.claim_recovery_action(path) is None
    assert len(restarts) == 1


def test_verification_persistence_failure_rolls_back_recovered_and_prevents_replay(
    approved_recovery, mock_docker, mock_restart, monkeypatch, caplog,
):
    path, incident, clock = approved_recovery
    use_verification_http(monkeypatch, clock, lambda request: httpx.Response(200))
    with closing(db.connect(path)) as connection, connection:
        connection.execute(
            """
            CREATE TRIGGER reject_verification_result BEFORE UPDATE ON actions
            WHEN NEW.status = 'succeeded'
            BEGIN SELECT RAISE(ABORT, 'cannot store verification'); END
            """
        )
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False))
    restarts = mock_restart()
    with caplog.at_level(logging.INFO, logger="backend.executor"):
        with pytest.raises(sqlite3.IntegrityError, match="cannot store verification"):
            asyncio.run(executor._execute_claim(path, db.claim_recovery_action(path)))
    outcome = json.loads(caplog.records[-1].getMessage())
    assert outcome["event"] == "verification_finished"
    assert outcome["outcome"] == "persistence_unconfirmed"
    assert "cannot store verification" not in caplog.text
    report, action = execution_report(path, incident)
    assert (report.incident.state, action["status"]) == ("verifying", "claimed")
    assert report.incident.verification is None and action["result_json"] is None
    assert report.audit[-1].event_type == "verifying"
    assert db.claim_recovery_action(path) is None
    assert db.resolve_interrupted_jobs(path, job="recovery") == 1
    interrupted, action = execution_report(path, incident)
    assert interrupted.incident.state == action["status"] == "failed"
    assert interrupted.audit[-1].event_type == "recovery_interrupted"
    assert db.claim_recovery_action(path) is None
    assert len(restarts) == 1


def test_verification_cannot_persist_recovered_after_its_deadline(
    approved_recovery, mock_docker, mock_restart, monkeypatch,
):
    path, incident, clock = approved_recovery
    use_verification_http(monkeypatch, clock, lambda request: httpx.Response(200))
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False))
    restarts = mock_restart()
    finish = db.finish_recovery

    def delayed_write(*args, **kwargs):
        assert kwargs["verification"].healthy
        monkeypatch.setattr(db, "monotonic", lambda: kwargs["verification_deadline"])
        return finish(*args, **kwargs)

    monkeypatch.setattr(executor, "finish_recovery", delayed_write)
    asyncio.run(executor._execute_claim(path, db.claim_recovery_action(path)))
    report, action = execution_report(path, incident)
    assert report.incident.state == action["status"] == "failed"
    assert report.incident.verification.healthy is False
    assert "deadline elapsed before persistence" in report.incident.verification.detail
    assert len(restarts) == 1


def test_runtime_observations_continue_while_verification_http_is_pending(
    approved_recovery, mock_restart, monkeypatch,
):
    path, incident, clock = approved_recovery
    monkeypatch.setattr(executor, "POLL_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(executor, "_ACTION_POLL_INTERVAL_SECONDS", 0.02)
    mock_restart()

    async def inspect(*, include_logs=True):
        return RuntimeObservation(service_id="demo-api", state="exited", observed_at=clock[0], logs=[])

    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def health(request):
            entered.set()
            await release.wait()
            return httpx.Response(200)

        use_verification_http(monkeypatch, clock, health)
        worker = asyncio.create_task(executor._run_worker(path))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            published_after = NOW + timedelta(seconds=1)
            clock[0] = published_after
            async with asyncio.timeout(5):
                while db.get_latest_runtime_observation(path, "demo-api").observed_at < published_after:
                    await asyncio.sleep(0.01)
            assert db.get_incident(path, incident.id).state == "verifying"
            assert not release.is_set()
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    monkeypatch.setattr(executor, "inspect_runtime", inspect)
    asyncio.run(exercise())
    assert db.resolve_interrupted_jobs(path, job="recovery") == 1
    assert db.get_incident(path, incident.id).state == "failed"
    assert db.claim_recovery_action(path) is None
