from __future__ import annotations

import asyncio

import pytest
import yuxi.infrastructure.worker_health as job_health
import yuxi.modules.system.readiness as readiness_service

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]


@pytest.fixture(autouse=True)
def reset_readiness_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """隔离各测试的进程内 readiness cache。"""

    monkeypatch.setattr(readiness_service, "_readiness_cache", None)
    readiness_service._readiness_inflight.clear()

    class HealthyWorkerRedis:
        async def get(self, key: str) -> str:
            return f"healthy:{key}"

        async def pttl(self, key: str) -> int:
            if key == readiness_service.WORKER_HEALTH_KEY:
                return readiness_service.WORKER_HEALTH_MAX_TTL_MS
            if key == readiness_service.WORKER_RECONCILIATION_HEALTH_KEY:
                return readiness_service.WORKER_RECONCILIATION_HEALTH_TTL_SECONDS * 1000
            return readiness_service.JOB_RECONCILIATION_HEALTH_TTL_SECONDS * 1000

    async def healthy_redis() -> HealthyWorkerRedis:
        return HealthyWorkerRedis()

    monkeypatch.setattr(readiness_service, "get_redis_client", healthy_redis)

    class HealthySandboxClient:
        async def require_ready(self) -> None:
            return None

    monkeypatch.setattr(readiness_service, "SandboxClient", lambda: HealthySandboxClient())


async def test_readiness_requires_startup_postgres_and_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok() -> None:
        return None

    monkeypatch.setattr(readiness_service, "_probe_postgres", ok)
    monkeypatch.setattr(readiness_service, "_probe_redis", ok)

    result = await readiness_service.get_readiness(startup_complete=True)

    assert result == {
        "status": "ready",
        "degraded": False,
        "checks": {
            "startup": {"status": "ok"},
            "postgres": {"status": "ok"},
            "redis": {"status": "ok"},
            "worker": {"status": "ok"},
            "studio_bridge": {"status": "ok", "mode": "disabled"},
        },
        "components": {"sandbox": {"status": "ok", "required": False}},
    }


async def test_readiness_preserves_each_failed_fact(monkeypatch: pytest.MonkeyPatch) -> None:
    async def postgres_failed() -> None:
        raise ConnectionError("database secret must not be returned")

    async def redis_ok() -> None:
        return None

    monkeypatch.setattr(readiness_service, "_probe_postgres", postgres_failed)
    monkeypatch.setattr(readiness_service, "_probe_redis", redis_ok)

    result = await readiness_service.get_readiness(startup_complete=False)

    assert result["status"] == "not_ready"
    assert result["checks"] == {
        "startup": {"status": "error", "code": "not_complete"},
        "postgres": {"status": "error", "code": "ConnectionError"},
        "redis": {"status": "ok"},
        "worker": {"status": "ok"},
        "studio_bridge": {"status": "ok", "mode": "disabled"},
    }
    assert result["degraded"] is False
    assert "secret" not in str(result)


async def test_readiness_probe_timeout_is_structured(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow() -> None:
        await asyncio.sleep(0.02)

    async def ok() -> None:
        return None

    monkeypatch.setattr(readiness_service, "READINESS_PROBE_TIMEOUT_SECONDS", 0.001)
    monkeypatch.setattr(readiness_service, "_probe_postgres", slow)
    monkeypatch.setattr(readiness_service, "_probe_redis", ok)

    result = await readiness_service.get_readiness(startup_complete=True)

    assert result["status"] == "not_ready"
    assert result["checks"]["postgres"] == {"status": "error", "code": "timeout"}


async def test_missing_worker_health_lease_blocks_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok() -> None:
        return None

    async def missing_worker() -> None:
        raise readiness_service.WorkerUnavailableError("must not leak")

    monkeypatch.setattr(readiness_service, "_probe_postgres", ok)
    monkeypatch.setattr(readiness_service, "_probe_redis", ok)
    monkeypatch.setattr(readiness_service, "_probe_worker", missing_worker)

    result = await readiness_service.get_readiness(startup_complete=True)

    assert result["status"] == "not_ready"
    assert result["checks"]["worker"] == {"status": "error", "code": "WorkerUnavailableError"}
    assert "must not leak" not in str(result)


@pytest.mark.parametrize("lease_value,ttl_ms", [(None, -2), ("stale", -1), ("expired", 0)])
async def test_worker_probe_rejects_missing_or_non_expiring_health_lease(
    monkeypatch: pytest.MonkeyPatch,
    lease_value: str | None,
    ttl_ms: int,
) -> None:
    class InvalidWorkerRedis:
        async def get(self, _key: str) -> str | None:
            return lease_value

        async def pttl(self, _key: str) -> int:
            return ttl_ms

    async def invalid_redis() -> InvalidWorkerRedis:
        return InvalidWorkerRedis()

    monkeypatch.setattr(readiness_service, "get_redis_client", invalid_redis)

    with pytest.raises(readiness_service.WorkerUnavailableError):
        await readiness_service._probe_worker()


async def test_worker_probe_requires_arq_and_reconciliation_leases_with_bounded_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[tuple[str, str]] = []

    class WorkerRedis:
        async def get(self, key: str) -> str:
            requested.append(("get", key))
            return "healthy"

        async def pttl(self, key: str) -> int:
            requested.append(("pttl", key))
            if key == readiness_service.WORKER_HEALTH_KEY:
                return readiness_service.WORKER_HEALTH_MAX_TTL_MS
            if key == readiness_service.WORKER_RECONCILIATION_HEALTH_KEY:
                return readiness_service.WORKER_RECONCILIATION_HEALTH_TTL_SECONDS * 1000
            return readiness_service.JOB_RECONCILIATION_HEALTH_TTL_SECONDS * 1000

    async def worker_redis() -> WorkerRedis:
        return WorkerRedis()

    monkeypatch.setattr(readiness_service, "get_redis_client", worker_redis)

    await readiness_service._probe_worker()

    assert requested == [
        ("get", readiness_service.WORKER_HEALTH_KEY),
        ("pttl", readiness_service.WORKER_HEALTH_KEY),
        ("get", readiness_service.WORKER_RECONCILIATION_HEALTH_KEY),
        ("pttl", readiness_service.WORKER_RECONCILIATION_HEALTH_KEY),
        ("get", job_health.JOB_RECONCILIATION_HEALTH_KEY),
        ("pttl", job_health.JOB_RECONCILIATION_HEALTH_KEY),
    ]


async def test_required_component_blocks_readiness_while_optional_failure_is_degraded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ok() -> None:
        return None

    monkeypatch.setattr(readiness_service, "_probe_postgres", ok)
    monkeypatch.setattr(readiness_service, "_probe_redis", ok)

    required_failure = await readiness_service.get_readiness(
        startup_complete=True,
        startup_components={
            "default_agents": {"status": "error", "required": True, "code": "RuntimeError"},
            "builtin_mcp_servers": {"status": "error", "required": False, "code": "ConnectionError"},
        },
    )
    optional_failure = await readiness_service.get_readiness(
        startup_complete=True,
        startup_components={
            "default_agents": {"status": "ok", "required": True},
            "builtin_mcp_servers": {"status": "error", "required": False, "code": "ConnectionError"},
        },
    )

    assert required_failure["status"] == "not_ready"
    assert required_failure["degraded"] is True
    assert optional_failure["status"] == "ready"
    assert optional_failure["degraded"] is True
    assert "ConnectionError" in str(optional_failure["components"])


async def test_readiness_cache_is_single_flight_and_returns_independent_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"postgres": 0, "redis": 0}

    async def postgres() -> None:
        calls["postgres"] += 1
        await asyncio.sleep(0)

    async def redis() -> None:
        calls["redis"] += 1
        await asyncio.sleep(0)

    monkeypatch.setattr(readiness_service, "_probe_postgres", postgres)
    monkeypatch.setattr(readiness_service, "_probe_redis", redis)
    monkeypatch.setattr(readiness_service, "READINESS_CACHE_TTL_SECONDS", 10)
    components = {"single_flight": {"status": "ok", "required": True}}

    results = await asyncio.gather(
        *(readiness_service.get_readiness(startup_complete=True, startup_components=components) for _ in range(5))
    )
    results[0]["checks"]["postgres"]["status"] = "mutated"
    cached = await readiness_service.get_readiness(startup_complete=True, startup_components=components)

    assert calls == {"postgres": 1, "redis": 1}
    assert cached["checks"]["postgres"]["status"] == "ok"


async def test_live_vector_failure_overrides_successful_startup(monkeypatch):
    """已经启动成功的知识组件在向量库离线时必须拒绝接流量。"""

    async def ok():
        return None

    async def offline():
        raise ConnectionError("private authentication context")

    async def delayed():
        return {"status": "warning", "active": 1, "oldest_seconds": 181, "threshold_seconds": 180}

    for name in ("_probe_postgres", "_probe_redis"):
        monkeypatch.setattr(readiness_service, name, ok)
    monkeypatch.setattr(readiness_service, "_probe_milvus", offline)
    monkeypatch.setattr(readiness_service, "_index_backlog", delayed)
    required = {"knowledge_base": {"status": "ok", "required": True}}
    result = await readiness_service.get_readiness(startup_complete=True, startup_components=required)
    assert result["status"] == "not_ready" and result["degraded"]
    assert result["checks"]["milvus"] == {"status": "error", "code": "ConnectionError"}
    assert result["signals"]["knowledge_index"]["oldest_seconds"] == 181
    monkeypatch.setattr(readiness_service, "_readiness_cache", None)
    monkeypatch.setattr(readiness_service, "_probe_milvus", ok)
    result = await readiness_service.get_readiness(startup_complete=True, startup_components=required)
    assert result["status"] == "ready" and result["degraded"]
    result = await readiness_service.get_readiness(
        startup_complete=True, startup_components={"knowledge_base": {"status": "disabled", "required": False}}
    )
    assert result["status"] == "ready" and not result["degraded"] and "milvus" not in result["checks"]


@pytest.mark.parametrize(
    "dbs,existing,collection_code,valid",
    [([], False, 0, True), ([], True, 0, False), (["test"], True, 800, False), (["test"], True, 0, True)],
)
async def test_probe_uses_configured_database_and_application_status(monkeypatch, dbs, existing, collection_code, valid):
    """区分尚无资源的首次启动、业务库丢失及 HTTP 200 携带的 Milvus 错误。"""
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    import httpx

    client = httpx.AsyncClient
    paths = []

    def reply(request):
        paths.append(request.url.path)
        assert request.headers["Authorization"] == "Bearer test-token"
        if request.url.path.endswith("/databases/list"):
            return httpx.Response(200, json={"code": 0, "data": dbs})
        assert request.url.path.endswith("/collections/list")
        import json

        assert json.loads(request.content) == {"dbName": "test"}
        return httpx.Response(200, json={"code": collection_code, "data": []})

    @asynccontextmanager
    async def database():
        yield AsyncMock(scalar=AsyncMock(return_value=existing))

    monkeypatch.setenv("MILVUS_URI", "http://vector.invalid")
    monkeypatch.setenv("MILVUS_DB", "test")
    monkeypatch.setenv("MILVUS_TOKEN", "test-token")
    monkeypatch.setattr(readiness_service.pg_manager, "get_async_session_context", database)
    monkeypatch.setattr(readiness_service.httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(reply), **kwargs))
    if valid:
        await readiness_service._probe_milvus()
    else:
        with pytest.raises(RuntimeError):
            await readiness_service._probe_milvus()
    assert len(paths) == (2 if dbs else 1)


async def test_partial_studio_bridge_config_blocks_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok() -> None:
        return None

    monkeypatch.setattr(readiness_service, "_probe_postgres", ok)
    monkeypatch.setattr(readiness_service, "_probe_redis", ok)
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.delenv("YUXI_STUDIO_SIGNING_KEY", raising=False)

    result = await readiness_service.get_readiness(startup_complete=True)

    assert result["status"] == "not_ready"
    assert result["checks"]["studio_bridge"] == {"status": "error", "code": "invalid_config"}
