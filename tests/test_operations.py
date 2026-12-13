import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sdlc_platform import operations
from sdlc_platform.live import sandbox
from sdlc_platform.live.policy import GateError


def test_disk_blocks_before_verification(monkeypatch):
    monkeypatch.setattr(
        operations.shutil, "disk_usage", lambda p: SimpleNamespace(total=10 * 1024**3, free=1024)
    )
    monkeypatch.setattr(sandbox, "image_id", lambda: pytest.fail("Docker must not start on full disk"))
    with pytest.raises(GateError, match="free disk"):
        sandbox.verify({}, {}, "test")


def test_health_degrades_without_leaking_exception(monkeypatch):
    def fail():
        raise RuntimeError("secret-token-value")

    monkeypatch.setattr(operations, "database", fail)
    monkeypatch.setattr(operations, "runner_health", lambda: {"ready": False})
    monkeypatch.setattr(operations, "watcher", lambda: {"healthy": False})
    result = asyncio.run(
        operations.health(
            SimpleNamespace(service_client=SimpleNamespace(check_health=AsyncMock(return_value=False)))
        )
    )
    assert result["database"]["status"] == "unavailable"
    assert result["temporal"]["status"] == "unhealthy"
    assert result["sandbox"]["status"] == "unknown"
    assert "secret-token-value" not in str(result)
    assert result["policy"]["merge"] == "Manual"


def test_cleanup_attempted_when_copy_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr(operations, "require_disk", lambda: None)

    def docker(*args, **kwargs):
        calls.append(args)
        if args[0] == "cp":
            raise GateError("copy failed")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(sandbox, "docker", docker)
    with pytest.raises(GateError, match="copy failed"):
        sandbox.verify({"README.md": "test"}, {}, "test")
    assert calls[-1][:2] == ("rm", "-f")


def test_health_ok_has_vector_schema_and_no_credentials(monkeypatch):
    from sdlc_platform.repositories.context import scope

    monkeypatch.setattr(
        operations, "database", lambda: {"status": "ok", "pgvector": "0.8.0", "schema_version": 10}
    )
    monkeypatch.setattr(
        operations, "runner_health", lambda: {"ready": True, "sandbox": "ok", "token": "do-not-return"}
    )
    monkeypatch.setattr(operations, "watcher", lambda: {"healthy": True, "private": "do-not-return"})
    with scope({"repository": "org/auto", "plan_approval_mode": "auto_when_clear"}):
        value = asyncio.run(
            operations.health(
                SimpleNamespace(service_client=SimpleNamespace(check_health=AsyncMock(return_value=True)))
            )
        )
    assert value["sandbox"]["status"] == "ok"
    assert "Auto-approve clear plans" in value["policy"]["plan_approval"]
    assert "checked_at" in value
    assert "do-not-return" not in str(value)


def test_host_disk_blocks_even_if_docker_vm_has_space(monkeypatch):
    monkeypatch.setenv("SDLC_HOST_DISK_PROBE", "/host-disk")
    monkeypatch.setattr(
        operations.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=100 * 1024**3, free=1024 if p == "/host-disk" else 50 * 1024**3),
    )
    with pytest.raises(GateError, match="free disk"):
        operations.require_disk()


def test_disk_boundary_and_recheck(monkeypatch):
    free = operations.MIN_FREE_BYTES
    monkeypatch.delenv("SDLC_HOST_DISK_PROBE", raising=False)
    monkeypatch.setattr(
        operations.shutil, "disk_usage", lambda path: SimpleNamespace(total=10**11, free=free)
    )
    assert operations.require_disk()["status"] == "warning"
    free += 1
    assert operations.require_disk()["status"] == "warning"
    free -= 2
    with pytest.raises(operations.GateError):
        operations.require_disk()
