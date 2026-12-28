from types import SimpleNamespace
from unittest.mock import Mock

import backend.monitor as monitor
from backend.schemas import Probe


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


def test_check_and_record_continues_after_database_write_failure(monkeypatch, capsys):
    results = [
        {
            "service_id": service_id,
            "observed_at": "2026-12-28T00:00:00Z",
            "status_code": 200,
            "latency_ms": 20.0,
            "healthy": True,
            "error_kind": None,
        }
        for service_id in ("demo-api", "demo-dependency")
    ]
    probe = Mock(side_effect=results)
    record_probe = Mock(side_effect=(RuntimeError("private detail"), None))
    monkeypatch.setattr(monitor, "probe", probe)
    monkeypatch.setattr(monitor, "record_probe", record_probe)

    monitor.check_and_record("test.db")

    assert [call.args[0] for call in probe.call_args_list] == [
        "demo-api",
        "demo-dependency",
    ]
    assert record_probe.call_count == 2
    output = capsys.readouterr().out
    assert "Database write failed for demo-api." in output
    assert "private detail" not in output


def test_main_initializes_once_and_ctrl_c_stops_after_one_cycle(monkeypatch, capsys):
    settings = SimpleNamespace(db_path="test.db")
    load_settings = Mock(return_value=settings)
    init_db = Mock()
    probe = Mock(
        side_effect=[
            {
                "service_id": "demo-api",
                "observed_at": "2026-12-28T00:00:00Z",
                "status_code": 200,
                "latency_ms": 20.0,
                "healthy": True,
                "error_kind": None,
            },
            {
                "service_id": "demo-dependency",
                "observed_at": "2026-12-28T00:00:01Z",
                "status_code": 200,
                "latency_ms": 25.0,
                "healthy": True,
                "error_kind": None,
            },
        ]
    )
    incident = SimpleNamespace(id="incident-1")
    record_probe = Mock(side_effect=(incident, None))
    sleep = Mock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr(monitor, "load_settings", load_settings)
    monkeypatch.setattr(monitor, "init_db", init_db)
    monkeypatch.setattr(monitor, "probe", probe)
    monkeypatch.setattr(monitor, "record_probe", record_probe)
    monkeypatch.setattr(monitor, "sleep", sleep)

    monitor.main()

    load_settings.assert_called_once_with()
    init_db.assert_called_once_with(settings.db_path)
    assert probe.call_count == 2
    assert record_probe.call_count == 2
    sleep.assert_called_once_with(monitor.POLL_INTERVAL_SECONDS)
    output = capsys.readouterr().out
    assert "incident-1" in output
    assert "Monitor stopped." in output
