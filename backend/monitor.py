import json
from datetime import datetime, timedelta, timezone
from time import perf_counter, sleep
from uuid import uuid4

import httpx

from backend.config import load_settings
from backend.db import (
    get_episode_runtime_observations,
    get_latest_runtime_observation,
    get_latest_service_status,
    init_db,
    record_probe,
)
from backend.schemas import EvidenceItem, Probe

SERVICE_URLS = {
    "demo-dependency": "http://127.0.0.1:8002/health",
    "demo-api": "http://127.0.0.1:8001/health",
}
TIMEOUT_SECONDS = 1.5
SLOW_THRESHOLD_MS = 750
POLL_INTERVAL_SECONDS = 2
EVIDENCE_MAX_ITEMS = 20
EVIDENCE_MAX_MESSAGE_CHARS = 500
EVIDENCE_MAX_JSON_BYTES = 12_000  # Match the persisted EvidenceSnapshot limit.
EVIDENCE_FRESHNESS_SECONDS = 6
CLIENT = httpx.Client(trust_env=False)


def probe(service_id: str) -> dict[str, object]:
    url = SERVICE_URLS[service_id]
    observed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    started_at = perf_counter()

    try:
        response = CLIENT.get(url, timeout=TIMEOUT_SECONDS)
        status_code = response.status_code
    except httpx.TimeoutException:
        latency_ms = round((perf_counter() - started_at) * 1000, 2)
        return {
            "service_id": service_id,
            "observed_at": observed_at,
            "status_code": None,
            "latency_ms": latency_ms,
            "healthy": False,
            "error_kind": "timeout",
        }
    except httpx.RequestError:
        latency_ms = round((perf_counter() - started_at) * 1000, 2)
        return {
            "service_id": service_id,
            "observed_at": observed_at,
            "status_code": None,
            "latency_ms": latency_ms,
            "healthy": False,
            "error_kind": "connection_error",
        }

    latency_ms = round((perf_counter() - started_at) * 1000, 2)
    if status_code != 200:
        error_kind = "http_error"
    elif latency_ms > SLOW_THRESHOLD_MS:
        error_kind = "slow"
    else:
        error_kind = None

    return {
        "service_id": service_id,
        "observed_at": observed_at,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "healthy": status_code == 200,
        "error_kind": error_kind,
    }


def _is_fresh(observed_at: datetime | str | None) -> bool:
    if observed_at is None:
        return False
    if isinstance(observed_at, str):
        observed_at = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    age = (datetime.now(timezone.utc) - observed_at).total_seconds()
    return 0 <= age <= EVIDENCE_FRESHNESS_SECONDS


def _evidence_json_size(items: list[EvidenceItem]) -> int:
    payload = [item.model_dump(mode="json") for item in items]
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _append_evidence(items: list[EvidenceItem], item: EvidenceItem) -> bool:
    if len(items) >= EVIDENCE_MAX_ITEMS:
        return False
    if _evidence_json_size([*items, item]) > EVIDENCE_MAX_JSON_BYTES:
        return False
    items.append(item)
    return True


def build_api_evidence(db_path: str, api_result: dict[str, object]) -> list[EvidenceItem]:
    observed_at = api_result["observed_at"]
    error_kind = api_result["error_kind"]
    probe_message = f"Probe reported {error_kind}" if error_kind else "Probe reported healthy"
    evidence = [
        EvidenceItem(
            id=str(uuid4()),
            kind="probe",
            service_id="demo-api",
            message=probe_message,
            observed_at=observed_at,
        )
    ]

    try:
        dependency_status = get_latest_service_status(db_path, "demo-dependency")
        if dependency_status is not None and _is_fresh(dependency_status.observed_at):
            dependency_message = (
                "dependency healthy" if dependency_status.healthy is True
                else "dependency unhealthy" if dependency_status.healthy is False
                else "dependency unknown"
            )
            dependency_observed_at = dependency_status.observed_at
        else:
            dependency_message = "dependency unknown"
            dependency_observed_at = observed_at
    except Exception:
        dependency_message = "dependency unknown"
        dependency_observed_at = observed_at

    _append_evidence(
        evidence,
        EvidenceItem(
            id=str(uuid4()),
            kind="dependency",
            service_id="demo-dependency",
            message=dependency_message,
            observed_at=dependency_observed_at,
        ),
    )

    try:
        runtime = get_latest_runtime_observation(db_path, "demo-api")
        runtime_is_fresh = runtime is not None and _is_fresh(runtime.observed_at)
        if runtime_is_fresh:
            runtime_message = {
                "exited": "container exited",
                "running": "container running",
            }.get(runtime.state, "runtime unknown")
            runtime_observed_at = runtime.observed_at
        else:
            runtime_message = "runtime unknown"
            runtime_observed_at = observed_at
    except Exception:
        runtime = None
        runtime_is_fresh = False
        runtime_message = "runtime unknown"
        runtime_observed_at = observed_at

    _append_evidence(
        evidence,
        EvidenceItem(
            id=str(uuid4()),
            kind="runtime",
            service_id="demo-api",
            message=runtime_message,
            observed_at=runtime_observed_at,
        ),
    )

    if not runtime_is_fresh or runtime is None or runtime.state == "unknown":
        return evidence

    log_observations = [runtime]
    if error_kind in {"timeout", "connection_error"}:
        try:
            log_observations = get_episode_runtime_observations(
                db_path, Probe(**api_result), runtime, now=datetime.now(timezone.utc),
            )
        except Exception:
            # Keep the runtime evidence even if log provenance cannot be established.
            return evidence

    seen_logs = set()
    for observation in log_observations:
        for line in observation.logs:
            if len(evidence) >= EVIDENCE_MAX_ITEMS:
                return evidence
            message = line[:EVIDENCE_MAX_MESSAGE_CHARS]
            while message and message not in seen_logs:
                log_item = EvidenceItem(
                    id=str(uuid4()),
                    kind="log",
                    service_id="demo-api",
                    message=message,
                    observed_at=observation.observed_at,
                )
                if _append_evidence(evidence, log_item):
                    seen_logs.add(message)
                    break
                message = message[:-1]

    return evidence


def check_and_record(db_path: str) -> None:
    dependency_result = probe("demo-dependency")
    print(dependency_result)
    try:
        dependency_incident = record_probe(db_path, Probe(**dependency_result))
    except Exception:
        print("Database write failed for demo-dependency.")
    else:
        if dependency_incident is not None:
            print(dependency_incident)

    api_result = probe("demo-api")
    print(api_result)
    try:
        evidence = build_api_evidence(db_path, api_result)
    except Exception:
        evidence = build_api_evidence_fallback(api_result)
    try:
        api_incident = record_probe(db_path, Probe(**api_result), evidence=evidence)
    except Exception:
        print("Database write failed for demo-api.")
    else:
        if api_incident is not None:
            print(api_incident)


def build_api_evidence_fallback(api_result: dict[str, object]) -> list[EvidenceItem]:
    error_kind = api_result["error_kind"]
    message = f"Probe reported {error_kind}" if error_kind else "Probe reported healthy"
    return [
        EvidenceItem(
            id=str(uuid4()),
            kind="probe",
            service_id="demo-api",
            message=message,
            observed_at=api_result["observed_at"],
        )
    ]


def main() -> None:
    settings = load_settings()
    init_db(settings.db_path)

    try:
        while True:
            check_and_record(settings.db_path)
            sleep(POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print("Monitor stopped.")


if __name__ == "__main__":
    main()
