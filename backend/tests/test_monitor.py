import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import backend.db as db
import backend.monitor as monitor
from backend.diagnosis import diagnose
from backend.schemas import Probe, RuntimeObservation


def timestamp_ago(seconds=0):
    return datetime.now(timezone.utc) - timedelta(seconds=seconds)


def probe_result(service_id, observed_at="2026-12-28T00:00:00Z"):
    return {
        "service_id": service_id,
        "observed_at": observed_at,
        "status_code": 200,
        "latency_ms": 20.0,
        "healthy": True,
        "error_kind": None,
    }


def http_response(status_code):
    return SimpleNamespace(status_code=status_code)


def assert_demo_api_incident_count(db_path, expected):
    with sqlite3.connect(db_path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM incidents WHERE service_id = ?", ("demo-api",)
        ).fetchone()[0]
    assert count == expected


def test_probe_successful_slow_response_is_healthy(monkeypatch):
    clock = iter((10.0, 10.8))
    monkeypatch.setattr(monitor, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(
        monitor.CLIENT,
        "get",
        Mock(return_value=SimpleNamespace(status_code=200)),
    )

    result = monitor.probe("demo-api")

    assert result["healthy"] is True
    assert result["error_kind"] == "slow"
    assert result["latency_ms"] == 800.0


def test_probe_non_200_response_is_http_error_even_when_slow(monkeypatch):
    clock = iter((10.0, 10.8))
    monkeypatch.setattr(monitor, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(
        monitor.CLIENT,
        "get",
        Mock(return_value=SimpleNamespace(status_code=503)),
    )

    result = monitor.probe("demo-api")

    assert result["healthy"] is False
    assert result["error_kind"] == "http_error"
    assert result["latency_ms"] == 800.0


def test_check_probes_dependency_first_and_attaches_fresh_evidence(monkeypatch):
    dependency_result = probe_result("demo-dependency")
    api_result = probe_result("demo-api")
    dependency_status = SimpleNamespace(healthy=True, observed_at=timestamp_ago())
    runtime = SimpleNamespace(
        state="exited",
        observed_at=timestamp_ago(),
        logs=["demo process stopped"],
    )
    probe = Mock(side_effect=(dependency_result, api_result))
    record_probe = Mock(return_value=None)
    monkeypatch.setattr(monitor, "probe", probe)
    monkeypatch.setattr(monitor, "record_probe", record_probe)
    monkeypatch.setattr(
        monitor, "get_latest_service_status", Mock(return_value=dependency_status)
    )
    monkeypatch.setattr(
        monitor, "get_latest_runtime_observation", Mock(return_value=runtime)
    )

    monitor.check_and_record("test.db")

    assert [call.args[0] for call in probe.call_args_list] == [
        "demo-dependency",
        "demo-api",
    ]
    assert record_probe.call_count == 2
    assert record_probe.call_args_list[0].args == (
        "test.db",
        Probe(**dependency_result),
    )
    api_call = record_probe.call_args_list[1]
    assert api_call.args == ("test.db", Probe(**api_result))
    evidence = api_call.kwargs["evidence"]
    assert [item.kind for item in evidence] == ["probe", "dependency", "runtime", "log"]
    assert [item.message for item in evidence] == [
        "Probe reported healthy",
        "dependency healthy",
        "container exited",
        "demo process stopped",
    ]
    assert len({item.id for item in evidence}) == len(evidence)


def test_stale_or_failed_reads_are_unknown_and_probe_is_recorded(monkeypatch):
    api_result = probe_result("demo-api")
    probe = Mock(side_effect=(probe_result("demo-dependency"), api_result))
    record_probe = Mock(return_value=None)
    monkeypatch.setattr(monitor, "probe", probe)
    monkeypatch.setattr(monitor, "record_probe", record_probe)
    monkeypatch.setattr(
        monitor,
        "get_latest_service_status",
        Mock(return_value=SimpleNamespace(healthy=True, observed_at=timestamp_ago(7))),
    )
    monkeypatch.setattr(
        monitor,
        "get_latest_runtime_observation",
        Mock(side_effect=RuntimeError("private detail")),
    )

    monitor.check_and_record("test.db")

    evidence = record_probe.call_args_list[1].kwargs["evidence"]
    assert [item.message for item in evidence] == [
        "Probe reported healthy",
        "dependency unknown",
        "runtime unknown",
    ]
    assert record_probe.call_count == 2


def test_status_read_failure_marks_dependency_unknown(monkeypatch):
    api_result = probe_result("demo-api")
    runtime = SimpleNamespace(
        state="running",
        observed_at=timestamp_ago(),
        logs=["fresh log"],
    )
    monkeypatch.setattr(
        monitor,
        "get_latest_service_status",
        Mock(side_effect=RuntimeError("private detail")),
    )
    monkeypatch.setattr(
        monitor,
        "get_latest_runtime_observation",
        Mock(return_value=runtime),
    )

    evidence = monitor.build_api_evidence("test.db", api_result)

    assert [item.message for item in evidence] == [
        "Probe reported healthy",
        "dependency unknown",
        "container running",
        "fresh log",
    ]

def test_evidence_list_respects_count_message_and_json_byte_limits(monkeypatch):
    api_result = probe_result("demo-api")
    monkeypatch.setattr(
        monitor,
        "get_latest_service_status",
        Mock(return_value=SimpleNamespace(healthy=False, observed_at=timestamp_ago())),
    )
    monkeypatch.setattr(
        monitor,
        "get_latest_runtime_observation",
        Mock(
            return_value=SimpleNamespace(
                state="running",
                observed_at=timestamp_ago(),
                logs=[str(index).zfill(2) + "λ" * 498 for index in range(40)],
            )
        ),
    )

    evidence = monitor.build_api_evidence("test.db", api_result)

    assert len(evidence) < 20
    assert all(len(item.message) <= 500 for item in evidence)
    assert 11_000 < monitor._evidence_json_size(evidence) <= 12_000


@pytest.fixture
def log_evidence_case(tmp_path, monkeypatch):
    path = tmp_path / "logs.db"
    db.init_db(path)
    now = datetime(2026, 12, 30, 3, 17, 30, tzinfo=timezone.utc)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(monitor, "datetime", FixedDatetime)
    monkeypatch.setattr(db, "_operation_time", lambda at: now if at is None else at)

    def api_probe(age, *, healthy=False):
        return Probe(
            service_id="demo-api", observed_at=now - timedelta(seconds=age),
            healthy=healthy, status_code=200 if healthy else None, latency_ms=20.0,
            error_kind=None if healthy else "timeout",
        )

    def observe(age, *logs, state="exited"):
        observation = RuntimeObservation(
            service_id="demo-api", state=state, observed_at=now - timedelta(seconds=age),
            logs=list(logs),
        )
        db.save_runtime_observation(path, observation)
        return observation.observed_at

    db.record_probe(path, Probe(**probe_result("demo-dependency", now)))
    return path, api_probe, observe


@pytest.mark.parametrize("log_age", [1, 4], ids=["latest-has-logs", "latest-has-empty-logs"])
def test_attaches_sanitized_logs_without_changing_runtime_citation(log_evidence_case, log_age):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(5))
    db.record_probe(path, api_probe(2))
    log_at = observe(log_age, "Shutting down", "Finished server process")
    latest_at = log_at if log_age == 1 else observe(1)
    probe = api_probe(0)

    evidence = monitor.build_api_evidence(str(path), probe.model_dump())
    incident = db.record_probe(path, probe, evidence=evidence)

    assert incident is not None
    probe_item, _, runtime, *logs = incident.evidence
    assert (runtime.kind, runtime.message, runtime.observed_at) == (
        "runtime", "container exited", latest_at,
    )
    assert [(item.kind, item.message, item.observed_at) for item in logs] == [
        ("log", "Shutting down", log_at),
        ("log", "Finished server process", log_at),
    ]
    assert len({item.id for item in incident.evidence}) == len(incident.evidence)
    assert diagnose(incident.evidence).evidence_ids == [probe_item.id, runtime.id]


def test_filters_stale_logs_and_keeps_six_second_boundary(log_evidence_case):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(7))
    db.record_probe(path, api_probe(2))
    observe(6.000001, "Shutting down")
    boundary = observe(6, "Finished server process")
    observe(1)

    evidence = monitor.build_api_evidence(str(path), api_probe(0).model_dump())

    assert [(item.message, item.observed_at) for item in evidence if item.kind == "log"] == [
        ("Finished server process", boundary),
    ]


def test_drops_logs_that_age_out_before_snapshot_is_stored(log_evidence_case, monkeypatch):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(7))
    db.record_probe(path, api_probe(2))
    observe(6, "Shutting down")
    observe(1)
    probe = api_probe(0)
    evidence = monitor.build_api_evidence(str(path), probe.model_dump())
    assert any(item.kind == "log" for item in evidence)

    collected = probe.observed_at + timedelta(microseconds=1)
    monkeypatch.setattr(db, "_operation_time", lambda at: collected if at is None else at)
    incident = db.record_probe(path, probe, evidence=evidence)

    assert {item.kind for item in incident.evidence} == {"probe", "dependency", "runtime"}


def test_snapshot_freshness_is_measured_after_the_write_lock(log_evidence_case, monkeypatch):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(7))
    db.record_probe(path, api_probe(2))
    observe(6, "Shutting down")
    fresh_at = observe(5, "Finished server process")
    observe(1)
    probe = api_probe(0)
    evidence = monitor.build_api_evidence(str(path), probe.model_dump())
    assert [item.message for item in evidence if item.kind == "log"] == [
        "Finished server process", "Shutting down",
    ]
    now = probe.observed_at
    persisted_at = now + timedelta(seconds=1)

    with closing(db.connect(path)) as lock:
        lock.execute("BEGIN IMMEDIATE")

        class ContendedConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                nonlocal now
                if sql == "BEGIN IMMEDIATE":
                    # Model the wait deterministically using a real SQLite lock conflict.
                    with pytest.raises(sqlite3.OperationalError) as blocked:
                        super().execute(sql, parameters)
                    assert blocked.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
                    now = persisted_at
                    lock.rollback()
                return super().execute(sql, parameters)

        def connect_with_contended_lock(db_path):
            connection = sqlite3.connect(db_path, timeout=0, factory=ContendedConnection)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            return connection

        with monkeypatch.context() as patch:
            patch.setattr(db, "connect", connect_with_contended_lock)
            patch.setattr(db, "_operation_time", lambda at: now if at is None else at)
            incident = db.record_probe(path, probe, evidence=evidence)

    assert incident is not None
    assert [(item.message, item.observed_at) for item in incident.evidence if item.kind == "log"] == [
        ("Finished server process", fresh_at),
    ]
    with closing(db.connect(path)) as connection:
        row = connection.execute(
            "SELECT snapshot_collected_at FROM incidents WHERE id = ?", (incident.id,),
        ).fetchone()
    assert datetime.fromisoformat(row["snapshot_collected_at"]) == persisted_at


@pytest.mark.parametrize("episode_break", ["healthy-probe", "probe-gap", "runtime-running", "runtime-unknown"])
def test_excludes_logs_before_episode_break(log_evidence_case, episode_break):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(9))
    observe(5, "Shutting down")
    if episode_break == "healthy-probe":
        db.record_probe(path, api_probe(4, healthy=True))
    elif episode_break.startswith("runtime"):
        db.record_probe(path, api_probe(6))
        observe(4, state=episode_break.removeprefix("runtime-"))
    db.record_probe(path, api_probe(2))
    eligible_at = observe(1.5, "Finished server process")
    observe(1)

    evidence = monitor.build_api_evidence(str(path), api_probe(0).model_dump())

    assert [(item.message, item.observed_at) for item in evidence if item.kind == "log"] == [
        ("Finished server process", eligible_at),
    ]


def test_historical_lookup_excludes_other_services(log_evidence_case):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(5))
    log_at = observe(4, "Shutting down")
    latest_at = observe(1)
    # Simulate a foreign runtime row in this temporary database despite the current schema constraint.
    with closing(db.connect(path)) as connection, connection:
        connection.execute("PRAGMA ignore_check_constraints = ON")
        connection.execute(
            "INSERT INTO runtime_observations VALUES ('demo-dependency', 'exited', ?, ?)",
            (db._storage_timestamp(latest_at), '["Finished server process"]'),
        )

    evidence = monitor.build_api_evidence(str(path), api_probe(0).model_dump())

    assert [(item.service_id, item.message, item.observed_at) for item in evidence if item.kind == "log"] == [
        ("demo-api", "Shutting down", log_at),
    ]


def test_deduplicates_logs_using_newest_observation_timestamp(log_evidence_case):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(5))
    earlier = observe(4, "Shutting down", "Finished server process")
    latest = observe(1, "Shutting down", "Shutting down")

    evidence = monitor.build_api_evidence(str(path), api_probe(0).model_dump())

    assert [(item.message, item.observed_at) for item in evidence if item.kind == "log"] == [
        ("Shutting down", latest),
        ("Finished server process", earlier),
    ]


@pytest.mark.parametrize(("age", "state"), [(1, "unknown"), (-1, "exited")], ids=["unknown", "future"])
def test_unusable_latest_runtime_cannot_borrow_an_earlier_exit(log_evidence_case, age, state):
    path, api_probe, observe = log_evidence_case
    db.record_probe(path, api_probe(5))
    db.record_probe(path, api_probe(2))
    observe(4, "Shutting down")
    observe(age, state=state)
    probe = api_probe(0)

    evidence = monitor.build_api_evidence(str(path), probe.model_dump())
    incident = db.record_probe(path, probe, evidence=evidence)
    diagnosis = diagnose(incident.evidence)
    claimed_exit = [
        item.model_copy(update={"message": "container exited"}) if item.kind == "runtime" else item
        for item in incident.evidence
    ]
    supported = diagnose(claimed_exit)
    assert supported.recommended_action == "restart_demo_api"
    db.claim_investigation(path, incident.id)
    result = db.finish_investigation(path, incident.id, supported, apply_recovery_policy=True)

    assert [(item.kind, item.message) for item in evidence if item.kind in {"runtime", "log"}] == [
        ("runtime", "runtime unknown"),
    ]
    assert diagnosis.recommended_action == "none"
    assert (result.state, result.proposal) == ("needs_review", None)
    assert db.claim_recovery_action(path) is None


def test_check_and_record_survives_database_write_failure(monkeypatch, capsys):
    probe = Mock(
        side_effect=(probe_result("demo-dependency"), probe_result("demo-api"))
    )
    record_probe = Mock(side_effect=(RuntimeError("private detail"), None))
    monkeypatch.setattr(monitor, "probe", probe)
    monkeypatch.setattr(monitor, "record_probe", record_probe)
    monkeypatch.setattr(
        monitor, "get_latest_service_status", Mock(return_value=None)
    )
    monkeypatch.setattr(
        monitor, "get_latest_runtime_observation", Mock(return_value=None)
    )

    monitor.check_and_record("test.db")

    assert record_probe.call_count == 2
    output = capsys.readouterr().out
    assert "Database write failed for demo-dependency." in output
    assert "private detail" not in output


def test_check_and_record_healthy_baseline_persists_status_without_incident(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "monitor.db"
    db.init_db(db_path)
    get = Mock(side_effect=[http_response(200), http_response(200)])
    monkeypatch.setattr(monitor.CLIENT, "get", get)

    monitor.check_and_record(str(db_path))

    status = db.get_latest_service_status(db_path, "demo-api")
    assert status is not None
    assert status.healthy is True
    assert status.consecutive_failures == 0
    assert_demo_api_incident_count(db_path, 0)
    assert [call.args[0] for call in get.call_args_list] == [
        monitor.SERVICE_URLS["demo-dependency"],
        monitor.SERVICE_URLS["demo-api"],
    ]


def test_check_and_record_failure_threshold_continued_failure_and_healthy_reset(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "monitor.db"
    db.init_db(db_path)

    clock = (
        datetime(2026, 12, 30, tzinfo=timezone.utc) + timedelta(microseconds=tick)
        for tick in range(100)
    )

    def controlled_now(tz=None):
        current = next(clock)
        return current if tz is None else current.astimezone(tz)

    monkeypatch.setattr(
        monitor,
        "datetime",
        SimpleNamespace(now=controlled_now, fromisoformat=datetime.fromisoformat),
    )

    # Each cycle probes demo-dependency first, followed by demo-api.
    responses = [http_response(503), http_response(503)] * 5
    responses.extend([http_response(200), http_response(200)])
    get = Mock(side_effect=responses)
    monkeypatch.setattr(monitor.CLIENT, "get", get)

    for expected_streak in (1, 2, 3):
        monitor.check_and_record(str(db_path))
        status = db.get_latest_service_status(db_path, "demo-api")
        assert status is not None
        assert status.healthy is False
        assert status.consecutive_failures == expected_streak

    with sqlite3.connect(db_path) as connection:
        incidents = connection.execute(
            "SELECT service_id, state FROM incidents WHERE service_id = ?",
            ("demo-api",),
        ).fetchall()
    assert incidents == [("demo-api", "detected")]
    assert_demo_api_incident_count(db_path, 1)

    for expected_streak in (4, 5):
        monitor.check_and_record(str(db_path))
        status = db.get_latest_service_status(db_path, "demo-api")
        assert status is not None
        assert status.healthy is False
        assert status.consecutive_failures == expected_streak
        assert_demo_api_incident_count(db_path, 1)

    monitor.check_and_record(str(db_path))
    status = db.get_latest_service_status(db_path, "demo-api")
    assert status is not None
    assert status.healthy is True
    assert status.consecutive_failures == 0
    with sqlite3.connect(db_path) as connection:
        incidents = connection.execute(
            "SELECT service_id, state FROM incidents WHERE service_id = ?",
            ("demo-api",),
        ).fetchall()
    assert incidents == [("demo-api", "detected")]
    assert_demo_api_incident_count(db_path, 1)

    assert [call.args[0] for call in get.call_args_list] == [
        url
        for _ in range(6)
        for url in (
            monitor.SERVICE_URLS["demo-dependency"],
            monitor.SERVICE_URLS["demo-api"],
        )
    ]


def test_main_initializes_once_and_ctrl_c_stops_after_one_cycle(monkeypatch, capsys):
    settings = SimpleNamespace(db_path="test.db")
    load_settings = Mock(return_value=settings)
    init_db = Mock()
    check_and_record = Mock()
    sleep = Mock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr(monitor, "load_settings", load_settings)
    monkeypatch.setattr(monitor, "init_db", init_db)
    monkeypatch.setattr(monitor, "check_and_record", check_and_record)
    monkeypatch.setattr(monitor, "sleep", sleep)

    monitor.main()

    load_settings.assert_called_once_with()
    init_db.assert_called_once_with(settings.db_path)
    check_and_record.assert_called_once_with(settings.db_path)
    sleep.assert_called_once_with(monitor.POLL_INTERVAL_SECONDS)
    assert "Monitor stopped." in capsys.readouterr().out
