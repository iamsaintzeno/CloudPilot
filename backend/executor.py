"""Publish read-only observations of the isolated demo API container."""

import asyncio
import json
import logging
import os
import re
import sqlite3
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Literal

from .config import REPO_ROOT, load_settings
from .db import init_db, save_runtime_observation
from .policy import FRESHNESS
from .schemas import RuntimeObservation


POLL_INTERVAL_SECONDS = 2.0
_SAMPLE_TIMEOUT_SECONDS = 2.0
_MAX_COMMAND_BYTES = 8192
_LOG_LINES = 8
_PROJECT = "cloudpilot-demo"
_SERVICE = "demo-api"
_COMPOSE_FILE = REPO_ROOT / "compose.yaml"
_DOCKER = ("docker", "--context", "default")
_CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
_DISCOVER = (
    *_DOCKER, "compose", "--project-directory", str(REPO_ROOT),
    "-f", str(_COMPOSE_FILE), "-p", _PROJECT,
    "ps", "--all", "--quiet", "--no-trunc", _SERVICE,
)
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
_LOGGER = logging.getLogger(__name__)


async def _read_docker(
    argv: tuple[str, ...], deadline: float, *, include_stderr: bool = False
) -> bytes | None:
    remaining = deadline - monotonic()
    if remaining <= 0:
        return None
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
                    return None
                output.extend(chunk)
            return bytes(output) if await process.wait() == 0 else None
    except (OSError, TimeoutError):
        return None
    finally:
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            with suppress(TimeoutError):
                async with asyncio.timeout(0.2):
                    while await process.stdout.read(4096):
                        pass
                    await process.wait()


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


async def inspect_runtime() -> RuntimeObservation:
    """Inspect only the named service and return unknown without a verified state."""
    deadline = monotonic() + _SAMPLE_TIMEOUT_SECONDS
    discovered = await _read_docker(_DISCOVER, deadline)
    container_id = (discovered or b"").decode("ascii", errors="replace").strip()
    if not _CONTAINER_ID.fullmatch(container_id):
        return RuntimeObservation(
            service_id=_SERVICE, state="unknown", observed_at=datetime.now(timezone.utc), logs=[]
        )

    inspected = await _read_docker(
        (*_DOCKER, "inspect", "--type", "container", "--format", _INSPECT_FORMAT, container_id),
        deadline,
    )
    observed_at = datetime.now(timezone.utc)
    try:
        data = json.loads(inspected) if inspected is not None else None
    except (ValueError, RecursionError):
        data = None
    state = _container_state(data, container_id)

    logs = []
    if state != "unknown":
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
    save_runtime_observation(db_path, observation)
    return observation


async def _poll_runtime(db_path: Path) -> None:
    while True:
        started = monotonic()
        try:
            await observe_once(db_path)
        except sqlite3.Error:
            _LOGGER.warning("Could not publish the demo-api runtime observation")
        await asyncio.sleep(max(0, POLL_INTERVAL_SECONDS - (monotonic() - started)))


def main() -> None:
    settings = load_settings()
    init_db(settings.db_path)
    try:
        asyncio.run(_poll_runtime(settings.db_path))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
