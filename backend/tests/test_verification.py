import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic

import httpx
import pytest

from backend import verification
from backend.schemas import Probe


RESTARTED_AT = datetime(2026, 12, 29, 10, tzinfo=timezone.utc)
ACTION_ID = "746f7ea6-84a8-42d5-87d7-b2f12c4be759"


@pytest.fixture
def scripted_rounds(monkeypatch):
    def install(rounds):
        counts = {service: 0 for service in verification.SERVICE_URLS}
        now = [RESTARTED_AT]

        async def probe(client, service):
            index = counts[service]
            counts[service] += 1
            if index >= len(rounds):
                await asyncio.Future()
            stamp = RESTARTED_AT + timedelta(seconds=index + 1)
            now[0] = max(now[0], stamp)
            fields = {
                "service_id": service, "observed_at": stamp, "healthy": True,
                "status_code": 200, "latency_ms": 5, "error_kind": None,
            }
            fields.update(rounds[index].get(service, {}))
            return Probe(**fields)

        monkeypatch.setattr(verification, "_probe_health", probe)
        monkeypatch.setattr(verification, "_utc_now", lambda: now[0])
        monkeypatch.setattr(verification, "_ROUND_INTERVAL_SECONDS", 0)
        return counts

    return install


def run_script(restarted_at=RESTARTED_AT, budget=0.5):
    async def run():
        def deny(request):
            pytest.fail("Unexpected HTTP request in scripted verification")

        return await verification.verify_recovery(
            restarted_at, monotonic() + budget,
            action_id=ACTION_ID,
            transport=httpx.MockTransport(deny),
        )

    return asyncio.run(run())


@pytest.mark.parametrize(("service", "failure"), [
    ("demo-api", {"healthy": False, "status_code": None, "error_kind": "timeout"}),
    ("demo-api", {"latency_ms": 751, "error_kind": "slow"}),
    ("demo-dependency", {"latency_ms": 751}),
    ("demo-dependency", {"healthy": False, "status_code": 503, "error_kind": "http_error"}),
    ("demo-api", {"observed_at": RESTARTED_AT + timedelta(seconds=2)}),
    ("demo-dependency", {"observed_at": RESTARTED_AT - timedelta(seconds=10)}),
    ("demo-api", {"observed_at": RESTARTED_AT}),
    ("demo-dependency", {"observed_at": RESTARTED_AT + timedelta(seconds=20)}),
])
def test_failed_round_resets_streak_before_three_new_successes(scripted_rounds, service, failure):
    counts = scripted_rounds([{}, {}, {service: failure}, {}, {}, {}])
    result = run_script()
    assert result.healthy is True
    assert result.checks == 3
    assert result.checked_at == RESTARTED_AT + timedelta(seconds=6)
    assert counts == {"demo-api": 6, "demo-dependency": 6}


def test_freshness_limit_applies_even_to_a_unique_post_restart_observation(monkeypatch):
    now = RESTARTED_AT + timedelta(seconds=9)
    old = RESTARTED_AT + timedelta(seconds=1)

    async def probe(client, service):
        return Probe(
            service_id=service, observed_at=old, healthy=True,
            status_code=200, latency_ms=5, error_kind=None,
        )

    monkeypatch.setattr(verification, "_probe_health", probe)
    monkeypatch.setattr(verification, "_utc_now", lambda: now)
    result = run_script(budget=0.1)
    assert not result.healthy and result.checks == 0
    assert "stale" in result.detail


def test_an_expired_attempt_does_not_contribute_checks_to_the_next(scripted_rounds):
    scripted_rounds([{}, {}])
    first = run_script(budget=0.1)
    assert not first.healthy and first.checks == 0
    assert "2 completed probe rounds" in first.detail

    counts = scripted_rounds([{}, {}, {}])
    second = run_script()
    assert second.healthy and second.checks == 3
    assert counts == {"demo-api": 3, "demo-dependency": 3}


def test_round_logs_capture_health_latency_and_streak_reset(scripted_rounds, caplog):
    scripted_rounds([{}, {"demo-dependency": {"latency_ms": 751}}, {}, {}, {}])
    with caplog.at_level(logging.INFO, logger="backend.executor.verification"):
        assert run_script().healthy

    events = [json.loads(record.getMessage()) for record in caplog.records]
    assert [event["round"] for event in events] == [1, 2, 3, 4, 5]
    assert [event["consecutive_successes"] for event in events] == [1, 0, 1, 2, 3]
    for number, event in enumerate(events, start=1):
        assert event["event"] == "verification_round"
        assert event["action_id"] == ACTION_ID
        assert event["timestamp"] == (RESTARTED_AT + timedelta(seconds=number)).isoformat()
        assert event["api_healthy"] is True
        assert event["api_latency_ms"] == 5
        assert event["dependency_healthy"] is (number != 2)
        assert event["dependency_latency_ms"] == (751 if number == 2 else 5)
        assert event["failure_reason"] == ("demo-dependency probe was slow" if number == 2 else None)


@pytest.mark.parametrize("latency", [750, 751])
def test_health_probe_uses_monitor_latency_boundary(monkeypatch, latency):
    readings = iter((0.0, latency / 1000))
    monkeypatch.setattr(verification, "monotonic", lambda: next(readings))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            return await verification._probe_health(client, "demo-dependency")

    result = asyncio.run(run())
    assert result.latency_ms == latency
    assert result.error_kind == (None if latency == 750 else "slow")


@pytest.mark.parametrize(("status", "headers"), [(200, {"Age": "0"}), (302, {"Location": "/unexpected"})])
def test_cached_responses_and_redirects_never_count(status, headers):
    calls = []

    async def handler(request):
        assert str(request.url) in verification.SERVICE_URLS.values()
        assert "no-cache" in request.headers["cache-control"]
        assert "no-store" in request.headers["cache-control"]
        assert request.headers["pragma"] == "no-cache"
        calls.append(str(request.url))
        return httpx.Response(status, headers=headers)

    async def run():
        return await verification.verify_recovery(
            RESTARTED_AT, monotonic() + 0.2, action_id=ACTION_ID, transport=httpx.MockTransport(handler),
        )

    result = asyncio.run(run())
    assert not result.healthy and result.checks == 0
    assert sorted(calls) == sorted(verification.SERVICE_URLS.values())
    assert ("cached" if status == 200 else "http_error") in result.detail


def test_deadline_cancels_both_inflight_http_requests():
    started = set()
    cancelled = set()

    async def handler(request):
        started.add(str(request.url))
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.add(str(request.url))

    async def run():
        return await verification.verify_recovery(
            RESTARTED_AT, monotonic() + 0.1, action_id=ACTION_ID, transport=httpx.MockTransport(handler),
        )

    result = asyncio.run(run())
    assert not result.healthy and result.checks == 0
    assert "0 completed probe rounds" in result.detail
    assert started == cancelled == set(verification.SERVICE_URLS.values())


def test_deadline_already_expired_means_no_http_requests():
    async def run():
        def unexpected(request):
            pytest.fail("An expired verification started a health request")

        return await verification.verify_recovery(
            RESTARTED_AT, monotonic() - 1, action_id=ACTION_ID, transport=httpx.MockTransport(unexpected),
        )

    result = asyncio.run(run())
    assert not result.healthy and result.checks == 0
