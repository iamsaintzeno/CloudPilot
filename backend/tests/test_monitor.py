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


def test_main_initializes_once_records_each_probe_and_prints_incident(monkeypatch, capsys):
    settings = SimpleNamespace(db_path="test.db")
    first_result = {
        "service_id": "demo-api",
        "observed_at": "2026-12-28T00:00:00Z",
        "status_code": 200,
        "latency_ms": 20.0,
        "healthy": True,
        "error_kind": None,
    }
    second_result = {
        "service_id": "demo-dependency",
        "observed_at": "2026-12-28T00:00:01Z",
        "status_code": 200,
        "latency_ms": 25.0,
        "healthy": True,
        "error_kind": None,
    }
    incident = SimpleNamespace(id="incident-1")
    load_settings = Mock(return_value=settings)
    init_db = Mock()
    record_probe = Mock(side_effect=(incident, None))
    monkeypatch.setattr(monitor, "load_settings", load_settings)
    monkeypatch.setattr(monitor, "init_db", init_db)
    monkeypatch.setattr(monitor, "record_probe", record_probe)
    monkeypatch.setattr(monitor, "probe", Mock(side_effect=(first_result, second_result)))

    monitor.main()

    load_settings.assert_called_once_with()
    init_db.assert_called_once_with(settings.db_path)
    assert [call.args[0] for call in monitor.probe.call_args_list] == [
        "demo-api",
        "demo-dependency",
    ]
    assert record_probe.call_count == 2
    assert record_probe.call_args_list[0].args == (
        settings.db_path,
        Probe(**first_result),
    )
    assert record_probe.call_args_list[1].args == (
        settings.db_path,
        Probe(**second_result),
    )
    assert "incident-1" in capsys.readouterr().out
