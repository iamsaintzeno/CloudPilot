from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import backend.monitor as monitor
from backend.schemas import Probe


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
                logs=["λ" * 500 for _ in range(40)],
            )
        ),
    )

    evidence = monitor.build_api_evidence("test.db", api_result)

    assert len(evidence) <= 20
    assert all(len(item.message) <= 500 for item in evidence)
    assert monitor._evidence_json_size(evidence) <= 12 * 1024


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
