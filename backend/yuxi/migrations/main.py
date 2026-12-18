"""应用初始化任务使用的当前 PostgreSQL Schema 基线。"""

from __future__ import annotations

from sqlalchemy import text

from yuxi.infrastructure.postgres.base import BusinessBase, KnowledgeBase
from yuxi.infrastructure.postgres.checkpointer import setup_langgraph_checkpointer
from yuxi.infrastructure.postgres.manager import PostgresManager
from yuxi.infrastructure.postgres.models import load_models
from yuxi.infrastructure.postgres.schema import (
    BUSINESS_SCHEMA_VERSION,
    KNOWLEDGE_SCHEMA_VERSION,
    YUDAO_SCHEMA_VERSION,
    get_schema_versions,
    require_workspace_schema,
)
from yuxi.migrations.legacy import upgrade_legacy_fork
from yuxi.migrations.managed_usage import install_managed_usage, upgrade_managed_usage_v2, upgrade_managed_usage_v3
from yuxi.migrations.schema import (
    create_business_tables,
    create_knowledge_tables,
    create_schema_version_table,
    drop_fresh_schema,
    ensure_business_schema,
    ensure_knowledge_schema,
    record_schema_version,
)


async def initialize_schema(manager: PostgresManager) -> None:
    """在初始化锁内建立空库基线，或把旧库升到当前结构。"""
    versions = await get_schema_versions(manager)
    current = {"business": BUSINESS_SCHEMA_VERSION, "knowledge": KNOWLEDGE_SCHEMA_VERSION, "yudao": YUDAO_SCHEMA_VERSION}
    if versions.get("initializing") == 1:
        # 该标记只在确认空库后提交；崩溃恢复只能清理本初始化器拥有的半成品。
        await drop_fresh_schema(manager)
        versions = {}
    if versions == current:
        if await _needs_legacy_upgrade(manager):
            await _upgrade_legacy(manager)
            await require_workspace_schema(manager)
            return
        await require_workspace_schema(manager)
        return
    if versions and await _upgrade_legacy(manager, versions):
        await require_workspace_schema(manager)
        return
    if versions:
        raise RuntimeError(f"Unsupported Yuxi schema versions: {versions}; required {current}")

    await _require_empty_database(manager)
    try:
        await create_schema_version_table(manager)
        await record_schema_version(manager, "initializing", 1)
        await create_business_tables(manager)
        await create_knowledge_tables(manager)
        await ensure_business_schema(manager)
        await ensure_knowledge_schema(manager)
        async with manager.async_engine.begin() as conn:
            await install_managed_usage(conn)
            await upgrade_managed_usage_v2(conn)
            await upgrade_managed_usage_v3(conn)
        await setup_langgraph_checkpointer(manager)
        await create_schema_version_table(manager)
        await record_schema_version(manager, "business", BUSINESS_SCHEMA_VERSION)
        await record_schema_version(manager, "knowledge", KNOWLEDGE_SCHEMA_VERSION)
        await record_schema_version(manager, "yudao", YUDAO_SCHEMA_VERSION)
        async with manager.async_engine.begin() as conn:
            await conn.execute(text("DELETE FROM yuxi_schema_migrations WHERE domain = 'initializing'"))
    except BaseException:
        await drop_fresh_schema(manager)
        raise


async def _needs_legacy_upgrade(manager: PostgresManager) -> bool:
    """同名 versions 下旧 v0.2.0 库仍缺上游结构，需要按旧库模式升级。"""
    async with manager.async_engine.connect() as conn:
        if await _table_exists(conn, "workspace_recent_files"):
            return False
        return (
            await _table_exists(conn, "sandbox_commands")
            or await _column_exists(conn, "sessions", "cooperation_name")
            or await _column_exists(conn, "skills", "tool_dependencies")
            or not await _column_exists(conn, "scheduled_agent_jobs", "target")
        )


async def _upgrade_legacy(manager: PostgresManager, versions: dict[str, int] | None = None) -> bool:
    """把 v0.2.0 或上游 v0.8.0 旧库升到当前结构与托管域版本；不认识的组合返回 False。"""
    if versions is not None:
        business, knowledge, yudao = versions.get("business"), versions.get("knowledge"), versions.get("yudao")
        if (
            knowledge != KNOWLEDGE_SCHEMA_VERSION
            or business not in {2, BUSINESS_SCHEMA_VERSION}
            or yudao not in {None, 2, YUDAO_SCHEMA_VERSION}
        ):
            return False
    async with manager.async_engine.begin() as conn:
        await upgrade_legacy_fork(conn)
        await conn.execute(
            text("UPDATE yuxi_schema_migrations SET version=:business WHERE domain='business'"),
            {"business": BUSINESS_SCHEMA_VERSION},
        )
        await conn.execute(
            text("""
                INSERT INTO yuxi_schema_migrations (domain, version, applied_at)
                VALUES ('yudao', :version, CURRENT_TIMESTAMP)
                ON CONFLICT (domain) DO UPDATE SET version=EXCLUDED.version, applied_at=EXCLUDED.applied_at
            """),
            {"version": YUDAO_SCHEMA_VERSION},
        )
    return True


async def _require_empty_database(manager: PostgresManager) -> None:
    """拒绝未版本化的旧库和上次初始化失败后留下的半成品。"""
    load_models()
    owned_tables = (
        set(BusinessBase.metadata.tables)
        | set(KnowledgeBase.metadata.tables)
        | {
            "sandbox_commands",  # 旧版同步操作仍可能留下待清理进程。
            "tasks",  # 已退役的后台作业表仍属于旧库。
            "conversations",  # 已退役的业务表仍属于旧库，禁止被当作空库。
            "agent_input_messages",
            "tool_calls",
            "checkpoint_writes",
            "checkpoint_blobs",
            "checkpoints",
            "checkpoint_migrations",
        }
    )
    async with manager.async_engine.connect() as conn:
        rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"))
        existing = owned_tables.intersection(rows.scalars().all())
    if existing:
        raise RuntimeError(f"Fresh Yuxi schema requires an empty database; found {', '.join(sorted(existing))}")


async def _table_exists(conn, name: str) -> bool:
    return bool(await conn.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name}))


async def _column_exists(conn, table: str, column: str) -> bool:
    return bool(
        await conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND table_name=:table AND column_name=:column)"
            ),
            {"table": table, "column": column},
        )
    )
