"""Observe the demo API and execute its single approved recovery operation."""

import asyncio
import json
import logging
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Literal

from .config import REPO_ROOT, load_settings
from .db import (
    ClaimedAction,
    begin_recovery_execution,
    claim_recovery_action,
    finish_recovery,
    init_db,
    mark_recovery_verifying,
    resolve_interrupted_jobs,
    save_runtime_observation,
)
from .policy import FRESHNESS
from .schemas import RuntimeObservation
from .verification import VERIFICATION_TIMEOUT_SECONDS, verify_recovery


POLL_INTERVAL_SECONDS = 2.0
_ACTION_POLL_INTERVAL_SECONDS = 1.0
_SAMPLE_TIMEOUT_SECONDS = 2.0
_RESTART_TIMEOUT_SECONDS = 15.0
_MAX_COMMAND_BYTES = 8192
_LOG_LINES = 8
_PROJECT = "cloudpilot-demo"
_SERVICE = "demo-api"
_COMPOSE_FILE = REPO_ROOT / "compose.yaml"
_DOCKER = ("docker", "--context", "default")
_CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
_COMPOSE = (
    *_DOCKER, "compose", "--project-directory", str(REPO_ROOT),
    "-f", str(_COMPOSE_FILE), "-p", _PROJECT,
)
_DISCOVER = (*_COMPOSE, "ps", "--all", "--quiet", "--no-trunc", _SERVICE)
_RESTART = (*_COMPOSE, "restart", "--no-deps", _SERVICE)
_INSPECT_FORMAT = (
    '{"id":{{json .Id}},'
    '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
    '"working_dir":{{json (index .Config.Labels "com.docker.compose.project.working_dir")}},'
    '"config_files":{{json (index .Config.Labels "com.docker.compose.project.config_files")}},'
    '"oneoff":{{json (index .Config.Labels "com.docker.compose.oneoff")}},'
    '"status":{{json .State.Status}},"running":{{json .State.Running}},'
    '"paused":{{json .State.Paused}},"restarting":{{json .State.Restarting}},'
    '"dead":{{json .State.Dead}}}'
)
_LIFECYCLE_LOG = re.compile(
    r"INFO:\s+(?P<message>Waiting for application startup\.|Application startup complete\."
    r"|Shutting down|Waiting for application shutdown\.|Application shutdown complete\.)"
)
_PROCESS_LOG = re.compile(r"INFO:\s+(?P<event>Started|Finished) server process \[[0-9]+\]")
_HEALTH_LOG = re.compile(
    r'INFO:\s+\S+ - "GET /health HTTP/[0-9.]+" (?P<status>200|503)(?: OK| Service Unavailable)?'
)
_LOGGER = logging.getLogger("backend.executor")


class _DockerCommandFailed(Exception):
    pass


async def _run_docker(
    argv: tuple[str, ...], deadline: float, *, include_stderr: bool = False
) -> bytes:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    environment = os.environ.copy()
    for name in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        environment.pop(name, None)
    process: asyncio.subprocess.Process | None = None
    try:
        async with asyncio.timeout(remaining):
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=REPO_ROOT,
                env=environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT if include_stderr else asyncio.subprocess.DEVNULL,
                limit=_MAX_COMMAND_BYTES,
            )
            output = bytearray()
            while chunk := await process.stdout.read(4096):
                if len(output) + len(chunk) > _MAX_COMMAND_BYTES:
                    raise _DockerCommandFailed
                output.extend(chunk)
            if await process.wait() != 0:
                raise _DockerCommandFailed
            return bytes(output)
    finally:
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            with suppress(TimeoutError):
                async with asyncio.timeout(0.2):
                    while await process.stdout.read(4096):
                        pass
                    await process.wait()


async def _read_docker(
    argv: tuple[str, ...], deadline: float, *, include_stderr: bool = False
) -> bytes | None:
    try:
        return await _run_docker(argv, deadline, include_stderr=include_stderr)
    except (OSError, TimeoutError, _DockerCommandFailed):
        return None


def _container_state(
    data: object, container_id: str
) -> Literal["running", "exited", "unknown"]:
    if not isinstance(data, dict):
        return "unknown"
    working_dir = data.get("working_dir")
    config_files = data.get("config_files")
    oneoff = data.get("oneoff")
    if (
        data.get("id") != container_id
        or data.get("project") != _PROJECT
        or data.get("service") != _SERVICE
        or not isinstance(working_dir, str)
        or Path(working_dir) != REPO_ROOT
        or not isinstance(config_files, str)
        or Path(config_files) != _COMPOSE_FILE
        or not isinstance(oneoff, str)
        or oneoff.casefold() != "false"
        or any(data.get(flag) is not False for flag in ("paused", "restarting", "dead"))
    ):
        return "unknown"
    if data.get("status") == "running" and data.get("running") is True:
        return "running"
    if data.get("status") == "exited" and data.get("running") is False:
        return "exited"
    return "unknown"


def _sanitize_logs(output: bytes) -> list[str]:
    """Keep known demo events and discard free-form text and request addresses."""
    logs = []
    for line in output.decode("utf-8", errors="replace").splitlines()[-_LOG_LINES:]:
        line = line.strip()
        if match := _LIFECYCLE_LOG.fullmatch(line):
            logs.append(match["message"])
        elif match := _PROCESS_LOG.fullmatch(line):
            logs.append(f"{match['event']} server process")
        elif match := _HEALTH_LOG.fullmatch(line):
            logs.append(f"GET /health {match['status']}")
    return logs


async def inspect_runtime(*, include_logs: bool = True) -> RuntimeObservation:
    """Inspect only the named service and return unknown without a verified state."""
    deadline = monotonic() + _SAMPLE_TIMEOUT_SECONDS
    discovered = await _read_docker(_DISCOVER, deadline)
    container_id = (discovered or b"").decode("ascii", errors="replace").strip()
    if not _CONTAINER_ID.fullmatch(container_id):
        return RuntimeObservation(
            service_id=_SERVICE, state="unknown", observed_at=_utc_now(), logs=[]
        )

    inspected = await _read_docker(
        (*_DOCKER, "inspect", "--type", "container", "--format", _INSPECT_FORMAT, container_id),
        deadline,
    )
    observed_at = _utc_now()
    try:
        data = json.loads(inspected) if inspected is not None else None
    except (ValueError, RecursionError):
        data = None
    state = _container_state(data, container_id)

    logs = []
    if include_logs and state != "unknown":
        output = await _read_docker(
            (
                *_DOCKER, "container", "logs", "--tail", str(_LOG_LINES),
                "--since", f"{FRESHNESS.total_seconds():g}s", container_id,
            ),
            deadline, include_stderr=True,
        )
        if output is not None:
            logs = _sanitize_logs(output)
    return RuntimeObservation(service_id=_SERVICE, state=state, observed_at=observed_at, logs=logs)


async def observe_once(db_path: Path | str) -> RuntimeObservation:
    observation = await inspect_runtime()
    await asyncio.to_thread(save_runtime_observation, db_path, observation)
    return observation


async def _poll_runtime(db_path: Path) -> None:
    while True:
        started = monotonic()
        try:
            await observe_once(db_path)
        except sqlite3.Error:
            _LOGGER.warning("Could not publish the demo-api runtime observation")
        await asyncio.sleep(max(0, POLL_INTERVAL_SECONDS - (monotonic() - started)))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _execute_claim(db_path: Path, claim: ClaimedAction) -> None:
    live_runtime = None
    if (
        claim.type == "restart_demo_api"
        and claim.target == _SERVICE
        and claim.expires_at > _utc_now()
    ):
        live_runtime = await inspect_runtime(include_logs=False)
    if not await asyncio.to_thread(begin_recovery_execution, db_path, claim, live_runtime):
        return

    if claim.expires_at <= _utc_now():
        await asyncio.to_thread(
            finish_recovery, db_path, claim.id, failure_detail="Recovery approval expired before execution",
        )
        return

    try:
        await _run_docker(_RESTART, monotonic() + _RESTART_TIMEOUT_SECONDS)
    except TimeoutError:
        failure = "Docker restart timed out. Execution outcome is uncertain; manual review required"
    except (OSError, _DockerCommandFailed):
        failure = "Docker restart failed or returned an ambiguous outcome; manual review required"
    else:
        deadline = monotonic() + VERIFICATION_TIMEOUT_SECONDS
        restarted_at = _utc_now()
        incident = await asyncio.to_thread(mark_recovery_verifying, db_path, claim.id)
        if incident is not None and incident.state == "verifying":
            await _verify_claim(db_path, claim.id, restarted_at, deadline)
        return
    await asyncio.to_thread(finish_recovery, db_path, claim.id, failure_detail=failure)


async def _verify_claim(db_path: Path, action_id: str, restarted_at: datetime, deadline: float) -> None:
    started = monotonic()
    verification = await verify_recovery(restarted_at, deadline, action_id=action_id)
    outcome = "persistence_unconfirmed"
    failure_reason = "Verification persistence could not be confirmed"
    try:
        incident = await asyncio.to_thread(
            finish_recovery, db_path, action_id, verification=verification, verification_deadline=deadline,
        )
        if incident is None:
            outcome = "state_changed"
            failure_reason = "Recovery action is no longer awaiting verification completion"
        else:
            outcome = incident.state
            if outcome == "recovered":
                failure_reason = None
            elif verification.healthy:
                failure_reason = "Verification deadline elapsed before persistence"
            else:
                failure_reason = "Verification timed out"
    finally:
        _LOGGER.info(json.dumps({
            "event": "verification_finished",
            "timestamp": _utc_now().isoformat(),
            "action_id": action_id,
            "outcome": outcome,
            "elapsed_ms": (monotonic() - started) * 1000,
            "failure_reason": failure_reason,
        }))


async def _poll_actions(db_path: Path) -> None:
    while True:
        started = monotonic()
        try:
            action = await asyncio.to_thread(claim_recovery_action, db_path)
            if action is not None:
                await _execute_claim(db_path, action)
        except sqlite3.Error:
            _LOGGER.warning("Could not persist recovery state")
        await asyncio.sleep(max(0, _ACTION_POLL_INTERVAL_SECONDS - (monotonic() - started)))


async def _run_worker(db_path: Path) -> None:
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(_poll_runtime(db_path))
        tasks.create_task(_poll_actions(db_path))


@contextmanager
def _worker_lock(db_path: Path) -> Iterator[None]:
    """Hold a process-owned lock during startup reconciliation and execution."""
    lock_path = db_path.with_name(f"{db_path.name}.executor.lock")
    with lock_path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("Could not acquire exclusive recovery worker lock") from error
        yield


def main() -> None:
    settings = load_settings()
    init_db(settings.db_path)
    with _worker_lock(settings.db_path):
        resolve_interrupted_jobs(settings.db_path, job="recovery")
        try:
            asyncio.run(_run_worker(settings.db_path))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    logging.basicConfig(format="%(message)s")
    _LOGGER.setLevel(logging.INFO)
    main()
