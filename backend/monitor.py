from datetime import datetime, timezone
from time import perf_counter, sleep

import httpx

from backend.config import load_settings
from backend.db import init_db, record_probe
from backend.schemas import Probe

SERVICE_URLS = {
    "demo-api": "http://127.0.0.1:8001/health",
    "demo-dependency": "http://127.0.0.1:8002/health",
}
TIMEOUT_SECONDS = 1.5
SLOW_THRESHOLD_MS = 750
POLL_INTERVAL_SECONDS = 2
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


def check_and_record(db_path: str) -> None:
    for service_id in SERVICE_URLS:
        result = probe(service_id)
        print(result)
        try:
            incident = record_probe(db_path, Probe(**result))
        except Exception:
            print(f"Database write failed for {service_id}.")
            continue

        if incident is not None:
            print(incident)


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
