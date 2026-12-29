"""Deterministic proposal gate for the disposable CloudPilot demo."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from .diagnosis import validate_diagnosis
from .schemas import Diagnosis, Incident, Proposal, RuntimeObservation, ServiceStatus


FRESHNESS = timedelta(seconds=6)
PROPOSAL_LIFETIME = timedelta(seconds=120)
_FAILED_PROBE_MESSAGES = {
    "connection_error": {"connection refused", "probe reported connection_error"},
    "timeout": {"probe reported timeout"},
}
_EXIT_MESSAGES = {"container exited", "exited"}
_HEALTHY_DEPENDENCY_MESSAGES = {"dependency healthy", "healthy", "probe reported healthy"}


def _fresh(observed_at: datetime | None, now: datetime) -> bool:
    return (
        observed_at is not None
        and observed_at.utcoffset() == timedelta(0)
        and timedelta(0) <= now - observed_at <= FRESHNESS
    )


def propose_recovery(
    incident: Incident,
    diagnosis: Diagnosis,
    *,
    api_status: ServiceStatus | None,
    dependency_status: ServiceStatus | None,
    runtime: RuntimeObservation | None,
    collected_at: datetime,
    snapshot_probe_error_kind: str,
    now: datetime,
    recent_runtime_observations: Sequence[RuntimeObservation] = (),
    existing_proposal: Proposal | None = None,
    existing_state: Literal["awaiting_approval", "recovering"] = "awaiting_approval",
) -> Proposal | None:
    """Build or revalidate a proposal against the same deterministic checks."""
    expected_state = existing_state if existing_proposal is not None else "investigating"
    if incident.state != expected_state or incident.service_id != "demo-api":
        return None
    if (
        now.utcoffset() != timedelta(0)
        or collected_at.utcoffset() != timedelta(0)
        or not incident.created_at <= collected_at <= now
    ):
        return None
    if existing_proposal is not None and (
        incident.proposal != existing_proposal or existing_proposal.expires_at <= now
    ):
        return None

    try:
        diagnosis = validate_diagnosis(
            diagnosis.model_dump_json(exclude={"source"}), incident.evidence, source=diagnosis.source
        )
    except (TypeError, ValueError):
        return None
    if diagnosis.certainty != "supported" or diagnosis.recommended_action != "restart_demo_api":
        return None

    if (
        api_status is None
        or api_status.id != "demo-api"
        or not _fresh(api_status.observed_at, now)
        or api_status.healthy is not False
        or api_status.status_code is not None
        or api_status.error_kind not in _FAILED_PROBE_MESSAGES
        or api_status.error_kind != snapshot_probe_error_kind
        or api_status.consecutive_failures < 3
    ):
        return None
    if (
        dependency_status is None
        or dependency_status.id != "demo-dependency"
        or not _fresh(dependency_status.observed_at, now)
        or dependency_status.healthy is not True
        or dependency_status.status_code != 200
        or dependency_status.error_kind is not None
    ):
        return None
    if (
        runtime is None
        or runtime.service_id != "demo-api"
        or runtime.state != "exited"
        or not _fresh(runtime.observed_at, now)
    ):
        return None

    ids = set(diagnosis.evidence_ids)
    cited = [item for item in incident.evidence if item.id in ids]
    if any(not _fresh(item.observed_at, collected_at) for item in cited):
        return None
    probes = [item for item in cited if item.kind == "probe" and item.service_id == "demo-api"]
    exits = [item for item in cited if item.kind == "runtime" and item.service_id == "demo-api"]
    if not exits or not any(item.observed_at == incident.created_at for item in probes):
        return None

    failed_messages = _FAILED_PROBE_MESSAGES[api_status.error_kind]
    if any(
        item.message.strip().casefold() not in failed_messages or item.observed_at > api_status.observed_at
        for item in probes
    ):
        return None

    oldest_exit = min(item.observed_at for item in exits)
    history = [
        item for item in (*recent_runtime_observations, runtime)
        if item.service_id == "demo-api" and item.observed_at >= oldest_exit
    ]
    if any(item.state != "exited" for item in history):
        return None
    observations = sorted({item.observed_at for item in history})
    if any(
        item.message.strip().casefold() not in _EXIT_MESSAGES
        or item.observed_at not in observations
        for item in exits
    ):
        return None
    if observations[-1] != runtime.observed_at or any(
        after - before > FRESHNESS for before, after in zip(observations, observations[1:])
    ):
        return None

    # Check recent structured observations even if the diagnosis omitted them.
    expected = {
        ("probe", "demo-api"): (failed_messages, min(item.observed_at for item in probes)),
        ("runtime", "demo-api"): (_EXIT_MESSAGES, oldest_exit),
        ("dependency", "demo-dependency"): (_HEALTHY_DEPENDENCY_MESSAGES, collected_at - FRESHNESS),
        ("probe", "demo-dependency"): (_HEALTHY_DEPENDENCY_MESSAGES, collected_at - FRESHNESS),
    }
    for item in incident.evidence:
        expectation = expected.get((item.kind, item.service_id))
        if expectation is not None:
            messages, since = expectation
            if item.observed_at >= since and (
                item.observed_at > collected_at or item.message.strip().casefold() not in messages
            ):
                return None

    return existing_proposal or Proposal(
        id=str(uuid4()),
        action="restart_demo_api",
        target="demo-api",
        expires_at=now + PROPOSAL_LIFETIME,
    )
