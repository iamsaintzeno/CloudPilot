"""Collect fresh health checks for one completed restart."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic

import httpx

from .monitor import SERVICE_URLS, SLOW_THRESHOLD_MS, TIMEOUT_SECONDS
from .policy import FRESHNESS
from .schemas import Probe, ProbeError, ServiceId, Verification


VERIFICATION_TIMEOUT_SECONDS = 15.0
_ROUND_INTERVAL_SECONDS = 1.0
_REQUIRED_CHECKS = 3
_SERVICES: tuple[ServiceId, ...] = ("demo-api", "demo-dependency")
_NO_CACHE = {"Cache-Control": "no-cache, no-store, max-age=0", "Pragma": "no-cache"}
_LOGGER = logging.getLogger("backend.executor.verification")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _probe_health(client: httpx.AsyncClient, service: ServiceId) -> Probe:
    observed_at = _utc_now()
    started = monotonic()
    status_code = None
    error: ProbeError | None = None
    cached = False
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            response = await client.get(SERVICE_URLS[service])
        status_code = response.status_code
        cached = "Age" in response.headers
    except (TimeoutError, httpx.TimeoutException):
        error = "timeout"
    except httpx.RequestError:
        error = "connection_error"

    latency_ms = (monotonic() - started) * 1000
    if error is None:
        if status_code != 200:
            error = "http_error"
        elif latency_ms > SLOW_THRESHOLD_MS:
            error = "slow"
    return Probe(
        service_id=service,
        observed_at=observed_at,
        status_code=status_code,
        latency_ms=latency_ms,
        healthy=status_code == 200 and not cached,
        error_kind=error,
    )


def _probe_failure(
    service: ServiceId, probe: Probe, last_seen: dict[ServiceId, datetime], now: datetime,
) -> str | None:
    if probe.service_id != service:
        return f"{service} observation was ambiguous"
    observed_at = probe.observed_at
    if not last_seen[service] < observed_at <= now:
        return f"{service} observation was duplicate, future-dated, or pre-restart"
    last_seen[service] = observed_at
    if not timedelta(0) <= now - observed_at <= FRESHNESS:
        return f"{service} observation was stale"
    if probe.error_kind is not None:
        return f"{service} probe reported {probe.error_kind}"
    if not probe.healthy or probe.status_code != 200 or probe.latency_ms is None:
        return f"{service} response was unhealthy, cached, or ambiguous"
    if probe.latency_ms > SLOW_THRESHOLD_MS:
        return f"{service} probe was slow"
    return None


async def verify_recovery(
    restarted_at: datetime,
    deadline: float,
    *,
    action_id: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Verification:
    """Return the result of this attempt with a deadline shared by every probe round."""
    streak = 0
    rounds = 0
    last_failure = None
    round_in_progress = False
    last_seen = dict.fromkeys(_SERVICES, restarted_at)
    try:
        async with asyncio.timeout(max(0, deadline - monotonic())):
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=TIMEOUT_SECONDS,
                headers=_NO_CACHE,
                transport=transport,
            ) as client:
                while monotonic() < deadline:
                    started = monotonic()
                    round_in_progress = True
                    probes = await asyncio.gather(*(_probe_health(client, service) for service in _SERVICES))
                    if monotonic() >= deadline:
                        break
                    round_in_progress = False
                    now = _utc_now()
                    rounds += 1
                    failures = [
                        _probe_failure(service, probe, last_seen, now)
                        for service, probe in zip(_SERVICES, probes)
                    ]
                    failure_reason = "; ".join(failure for failure in failures if failure is not None)
                    if failure_reason:
                        last_failure = failure_reason
                        streak = 0
                    else:
                        streak += 1
                    _LOGGER.info(json.dumps({
                        "event": "verification_round",
                        "timestamp": now.isoformat(),
                        "action_id": action_id,
                        "round": rounds,
                        "api_healthy": failures[0] is None,
                        "api_latency_ms": probes[0].latency_ms,
                        "dependency_healthy": failures[1] is None,
                        "dependency_latency_ms": probes[1].latency_ms,
                        "consecutive_successes": streak,
                        "failure_reason": failure_reason or None,
                    }))
                    if streak == _REQUIRED_CHECKS:
                        return Verification(
                            healthy=True, checks=_REQUIRED_CHECKS, checked_at=now,
                            detail="Three consecutive healthy probes",
                        )
                    await asyncio.sleep(max(0, started + _ROUND_INTERVAL_SECONDS - monotonic()))
    except TimeoutError:
        pass

    detail = f"Verification timed out after {rounds} completed probe rounds"
    if round_in_progress:
        streak = 0
    if last_failure is not None:
        detail += f". Last failure: {last_failure}"
    return Verification(healthy=False, checks=streak, checked_at=_utc_now(), detail=detail)
