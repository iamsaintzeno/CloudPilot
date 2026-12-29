import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from time import monotonic

import pytest

from backend import db, executor
from backend.policy import FRESHNESS


CONTAINER = "a" * 64


def docker_state(**overrides):
    return json.dumps({
        "id": CONTAINER,
        "project": "cloudpilot-demo",
        "service": "demo-api",
        "working_dir": str(executor.REPO_ROOT),
        "config_files": str(executor.REPO_ROOT / "compose.yaml"),
        "oneoff": "False",
        "status": "running",
        "running": True,
        "paused": False,
        "restarting": False,
        "dead": False,
        **overrides,
    }).encode()


@pytest.fixture
def mock_docker(monkeypatch):
    def install(*results):
        responses = iter(results)
        calls = []

        async def read(argv, deadline, *, include_stderr=False):
            calls.append((argv, deadline, include_stderr))
            return next(responses)

        monkeypatch.setattr(executor, "_read_docker", read)
        return calls

    return install


@pytest.mark.parametrize(("status", "running"), [("running", True), ("exited", False)])
def test_uses_only_fixed_read_commands_and_publishes_trusted_observation(tmp_path, mock_docker, status, running):
    path = tmp_path / "executor.db"
    db.init_db(path)
    calls = mock_docker(
        f"{CONTAINER}\r\n".encode(),
        docker_state(status=status, running=running),
        b'INFO: Started server process [1]\nINFO: 127.0.0.1:39021 - "GET /health HTTP/1.1" 503 Service Unavailable\n',
    )
    started = datetime.now(timezone.utc)
    observation = asyncio.run(executor.observe_once(path))
    assert observation.service_id == "demo-api"
    assert observation.state == status
    assert observation.logs == ["Started server process", "GET /health 503"]
    assert timedelta(0) <= observation.observed_at - started <= FRESHNESS
    assert db.get_latest_runtime_observation(path, "demo-api") == observation
    assert calls == [
        (
            (
                "docker", "--context", "default", "compose", "--project-directory", str(executor.REPO_ROOT),
                "-f", str(executor.REPO_ROOT / "compose.yaml"), "-p", "cloudpilot-demo",
                "ps", "--all", "--quiet", "--no-trunc", "demo-api",
            ),
            calls[0][1], False,
        ),
        (
            (
                "docker", "--context", "default", "inspect", "--type", "container", "--format",
                executor._INSPECT_FORMAT, CONTAINER,
            ),
            calls[0][1], False,
        ),
        (
            ("docker", "--context", "default", "container", "logs", "--tail", "8", "--since", "6s", CONTAINER),
            calls[0][1], True,
        ),
    ]
    assert ".Config.Env" not in calls[1][0][-2]


@pytest.mark.parametrize("output", [
    None, b"", b"no such service", b"--all", b"a" * 12,
    (CONTAINER + "\n" + "b" * 64).encode(),
])
def test_missing_or_ambiguous_discovery_is_unknown(mock_docker, output):
    calls = mock_docker(output)
    observation = asyncio.run(executor.inspect_runtime())
    assert (observation.state, observation.logs) == ("unknown", [])
    assert len(calls) == 1


@pytest.mark.parametrize("inspected", [
    None, b"{", b"[]",
    docker_state(id="b" * 64),
    docker_state(project="someone-else"),
    docker_state(service="demo-dependency"),
    docker_state(working_dir="different-checkout"),
    docker_state(config_files=None),
    docker_state(config_files=str(executor.REPO_ROOT / "compose.yaml") + ",override.yml"),
    docker_state(oneoff="True"),
    docker_state(oneoff=None),
    docker_state(status="restarting"),
    docker_state(status="paused", paused=True),
    docker_state(status="dead", dead=True, running=False),
    docker_state(status="created", running=False),
    docker_state(status="exited", running=True),
    docker_state(status="running", running="true"),
    docker_state(paused=None),
])
def test_identity_mismatch_and_ambiguous_state_never_read_logs(mock_docker, inspected):
    calls = mock_docker(CONTAINER.encode(), inspected)
    observation = asyncio.run(executor.inspect_runtime())
    assert (observation.state, observation.logs) == ("unknown", [])
    assert len(calls) == 2


def test_unavailable_logs_do_not_invalidate_trusted_state(mock_docker):
    mock_docker(CONTAINER.encode(), docker_state(status="exited", running=False), None)
    observation = asyncio.run(executor.inspect_runtime())
    assert (observation.state, observation.logs) == ("exited", [])


def test_log_sanitizer_drops_unstructured_content_and_caps_tail(mock_docker):
    output = (
        b"INFO: Waiting for application startup.\n" * 12 +
        b'INFO: 127.0.0.1:456 - "GET /health?token=SENSITIVE HTTP/1.1" 200 OK\n'
        b'authorization=Bearer SENSITIVE\n'
        b'INFO: Shutting down password=SENSITIVE\n'
        b'INFO: 127.0.0.1:457 - "GET /health HTTP/1.1" 200 OK\n'
    )
    mock_docker(CONTAINER.encode(), docker_state(), output)
    logs = asyncio.run(executor.inspect_runtime()).logs
    assert logs == ["Waiting for application startup."] * 4 + ["GET /health 200"]
    assert "SENSITIVE" not in str(logs)
    assert "127.0.0.1" not in str(logs)


def test_missing_docker_publishes_unknown_without_reusing_prior_exit(tmp_path, monkeypatch):
    path = tmp_path / "executor.db"
    db.init_db(path)
    prior = executor.RuntimeObservation(
        service_id="demo-api", state="exited",
        observed_at=datetime.now(timezone.utc) - timedelta(seconds=1), logs=[],
    )
    db.save_runtime_observation(path, prior)

    async def missing(*args, **kwargs):
        raise FileNotFoundError("Docker CLI unavailable")

    monkeypatch.setattr(executor.asyncio, "create_subprocess_exec", missing)
    observation = asyncio.run(executor.observe_once(path))
    assert observation.state == "unknown"
    assert observation.observed_at > prior.observed_at
    assert db.get_latest_runtime_observation(path, "demo-api") == observation


def test_command_timeout_and_oversized_output_are_discarded():
    stalled = (sys.executable, "-c", "import time; time.sleep(30)")
    noisy = (sys.executable, "-c", "print('a' * 50000)")
    assert asyncio.run(executor._read_docker(stalled, monotonic() + 0.3)) is None
    assert asyncio.run(executor._read_docker(noisy, monotonic() + 2.0)) is None


def test_ignores_remote_docker_overrides_and_uses_repo_cwd(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.invalid:2375")
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    called = False

    async def denied(*argv, **kwargs):
        nonlocal called
        called = True
        assert argv[:3] == ("docker", "--context", "default")
        assert kwargs["cwd"] == executor.REPO_ROOT
        assert "DOCKER_HOST" not in kwargs["env"] and "DOCKER_CONTEXT" not in kwargs["env"]
        raise PermissionError("Docker daemon unavailable")

    monkeypatch.setattr(executor.asyncio, "create_subprocess_exec", denied)
    assert asyncio.run(executor.inspect_runtime()).state == "unknown"
    assert called
