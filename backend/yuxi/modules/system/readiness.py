"""API 接流量前的核心依赖就绪探针。"""

from __future__ import annotations

import asyncio
import copy
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from sqlalchemy import text

from yuxi.infrastructure.observability.logging import logger
from yuxi.infrastructure.postgres.manager import pg_manager
from yuxi.infrastructure.redis import get_async_redis_client as get_redis_client
from yuxi.infrastructure.runtime_settings import get_studio_bridge_settings
from yuxi.infrastructure.worker_health import (
    JOB_RECONCILIATION_HEALTH_KEY,
    JOB_RECONCILIATION_HEALTH_TTL_SECONDS,
    WORKER_HEALTH_KEY,
    WORKER_HEALTH_MAX_TTL_MS,
    WORKER_RECONCILIATION_HEALTH_KEY,
    WORKER_RECONCILIATION_HEALTH_TTL_SECONDS,
)
from yuxi.modules.sandbox.client import SandboxClient

READINESS_PROBE_TIMEOUT_SECONDS = float(os.getenv("READINESS_PROBE_TIMEOUT_SECONDS", "2"))
READINESS_CACHE_TTL_SECONDS = float(os.getenv("READINESS_CACHE_TTL_SECONDS", "1"))
INDEX_BACKLOG_WARN_SECONDS = int(os.getenv("KNOWLEDGE_INDEX_BACKLOG_WARN_SECONDS", "180"))
_last_index_signal: str | None = None
Probe = Callable[[], Awaitable[None]]
_readiness_cache: tuple[tuple, float, dict[str, Any]] | None = None
_readiness_inflight: dict[tuple, asyncio.Task] = {}


async def _probe_postgres() -> None:
    """验证业务 PostgreSQL 连接能够执行查询。"""

    async with pg_manager.get_async_session_context() as session:
        await session.execute(text("SELECT 1"))


async def _probe_redis() -> None:
    """验证 Run 队列 Redis 能够响应命令。"""

    redis = await get_redis_client()
    await redis.ping()


class WorkerUnavailableError(RuntimeError):
    """当前队列没有完成启动且仍在续租的 worker。"""


async def _probe_worker() -> None:
    """验证 AgentRun worker 的短 TTL 健康事实仍然存在。"""

    redis = await get_redis_client()
    leases = (
        (WORKER_HEALTH_KEY, WORKER_HEALTH_MAX_TTL_MS),
        (WORKER_RECONCILIATION_HEALTH_KEY, WORKER_RECONCILIATION_HEALTH_TTL_SECONDS * 1000),
        (JOB_RECONCILIATION_HEALTH_KEY, JOB_RECONCILIATION_HEALTH_TTL_SECONDS * 1000),
    )
    for key, max_ttl_ms in leases:
        value = await redis.get(key)
        ttl_ms = await redis.pttl(key)
        if not value or ttl_ms <= 0 or ttl_ms > max_ttl_ms:
            raise WorkerUnavailableError("worker health lease missing or invalid")


async def _probe_milvus() -> None:
    """从 API 数据面以实际连接地址及凭据验证 Milvus 能处理数据库请求。"""
    base = (os.getenv("MILVUS_URI") or "http://localhost:19530").rstrip("/")
    token = os.getenv("MILVUS_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(trust_env=False, timeout=READINESS_PROBE_TIMEOUT_SECONDS) as client:
        response = await client.post(f"{base}/v2/vectordb/databases/list", headers=headers, json={})
        response.raise_for_status()
        databases = response.json()
        if databases.get("code") != 0 or not isinstance(databases.get("data"), list):
            raise RuntimeError("Milvus did not accept the probe")
        target = os.getenv("MILVUS_DB") or "yuxi"
        if target not in databases["data"]:
            # 首个知识库按需建库；已有知识资源时缺少目标库则不能接流量。
            async with pg_manager.get_async_session_context() as db:
                existing = await db.scalar(
                    text("SELECT EXISTS(SELECT 1 FROM knowledge_bases WHERE deleted_at IS NULL AND kb_type='milvus')")
                )
            if existing:
                raise RuntimeError("Configured Milvus database is unavailable")
            return
        response = await client.post(f"{base}/v2/vectordb/collections/list", headers=headers, json={"dbName": target})
        response.raise_for_status()
        collections = response.json()
        if collections.get("code") != 0 or not isinstance(collections.get("data"), list):
            raise RuntimeError("Configured Milvus database is unreadable")


async def _index_backlog() -> dict[str, Any]:
    """统计要求入库的未完成作业；纯解析或手工保留的 parsed 文件不计入积压。"""
    async with pg_manager.get_async_session_context() as db:
        row = (
            await db.execute(
                text("""
            SELECT count(*), coalesce(extract(epoch FROM (now() - min(created_at))), 0)
              FROM background_jobs
             WHERE status IN ('pending', 'running')
               AND (type = 'knowledge_index' OR
                    (type = 'knowledge_ingest' AND payload->'params'->>'auto_index' = 'true'))
        """)
            )
        ).one()
    count, age = int(row[0]), max(0, int(row[1]))
    warning = count > 0 and age >= INDEX_BACKLOG_WARN_SECONDS
    return {
        "status": "warning" if warning else "ok",
        "active": count,
        "oldest_seconds": age,
        "threshold_seconds": INDEX_BACKLOG_WARN_SECONDS,
    }


async def _index_signal() -> dict[str, Any]:
    """积压和观测异常按状态变化写告警，保留其他业务的接流量能力。"""
    global _last_index_signal
    try:
        signal = await asyncio.wait_for(_index_backlog(), READINESS_PROBE_TIMEOUT_SECONDS)
    except Exception as exc:
        signal = {"status": "error", "code": type(exc).__name__}
    status = signal["status"]
    if status != _last_index_signal:
        if status != "ok":
            logger.warning("知识索引作业告警 {}", signal)
        elif _last_index_signal is not None:
            logger.info("知识索引作业告警已恢复")
        _last_index_signal = status
    return signal


def _studio_bridge_check() -> dict[str, str]:
    """只校验芋道委托配置，不探测 Java 可达性，避免管理面抖动把引擎踢出流量。"""
    try:
        settings = get_studio_bridge_settings()
    except (ValueError, RuntimeError):
        return {"status": "error", "code": "invalid_config"}
    return {"status": "ok", "mode": "disabled" if settings is None else "managed" if settings.managed_execution else "delegated"}


async def _run_probe(probe: Probe) -> dict[str, str]:
    try:
        await asyncio.wait_for(probe(), timeout=READINESS_PROBE_TIMEOUT_SECONDS)
    except TimeoutError:
        return {"status": "error", "code": "timeout"}
    except Exception as exc:
        return {"status": "error", "code": type(exc).__name__}
    return {"status": "ok"}


def _component_snapshot(components: dict[str, dict[str, Any]] | None) -> tuple:
    """把启动组件状态规整为缓存 key，不包含异常消息或其他敏感值。"""

    return tuple(
        sorted(
            (
                str(name),
                str(component.get("status") or "unknown"),
                bool(component.get("required", False)),
                str(component.get("code") or ""),
            )
            for name, component in (components or {}).items()
            if isinstance(component, dict)
        )
    )


async def _compute_readiness(*, startup_complete: bool, component_snapshot: tuple) -> dict[str, Any]:
    """执行一次真实探针并合并启动组件事实。"""

    postgres, redis, worker, sandbox = await asyncio.gather(
        _run_probe(_probe_postgres),
        _run_probe(_probe_redis),
        _run_probe(_probe_worker),
        _run_probe(SandboxClient().require_ready),
    )
    components = {
        name: {
            "status": status,
            "required": required,
            **({"code": code} if code else {}),
        }
        for name, status, required, code in component_snapshot
    }
    components["sandbox"] = {**sandbox, "required": False}
    checks = {
        "startup": {"status": "ok"} if startup_complete else {"status": "error", "code": "not_complete"},
        "postgres": postgres,
        "redis": redis,
        "worker": worker,
        "studio_bridge": _studio_bridge_check(),
    }
    required_components_ready = all(component["status"] == "ok" for component in components.values() if component["required"])
    signals = {}
    if components.get("knowledge_base", {}).get("required"):
        checks["milvus"], signals["knowledge_index"] = await asyncio.gather(_run_probe(_probe_milvus), _index_signal())
    ready = all(check["status"] == "ok" for check in checks.values()) and required_components_ready
    degraded = any(component["status"] == "error" for component in components.values() if not component["required"])
    return {
        "status": "ready" if ready else "not_ready",
        "degraded": degraded or any(s["status"] != "ok" for s in signals.values()) or checks.get("milvus", {}).get("status") == "error",
        **({"signals": signals} if signals else {}),
        "checks": checks,
        "components": components,
    }


async def get_readiness(
    *,
    startup_complete: bool,
    startup_components: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """返回带短缓存与 single-flight 的结构化接流量事实。"""

    component_snapshot = _component_snapshot(startup_components)
    cache_key = (startup_complete, component_snapshot, id(_probe_postgres), id(_probe_redis), id(_probe_worker))
    now = time.monotonic()
    if _readiness_cache is not None:
        cached_key, expires_at, cached_result = _readiness_cache
        if cached_key == cache_key and now < expires_at:
            return copy.deepcopy(cached_result)

    job = _readiness_inflight.get(cache_key)
    if job is None:
        job = asyncio.create_task(_refresh_readiness(cache_key, startup_complete=startup_complete, component_snapshot=component_snapshot))
        _readiness_inflight[cache_key] = job
    return copy.deepcopy(await asyncio.shield(job))


async def _refresh_readiness(cache_key: tuple, *, startup_complete: bool, component_snapshot: tuple) -> dict[str, Any]:
    """在探针结束时更新缓存并释放任务，即使所有请求都已取消。"""
    global _readiness_cache

    try:
        result = await _compute_readiness(startup_complete=startup_complete, component_snapshot=component_snapshot)
        _readiness_cache = (cache_key, time.monotonic() + max(0.0, READINESS_CACHE_TTL_SECONDS), result)
        return result
    finally:
        _readiness_inflight.pop(cache_key, None)
