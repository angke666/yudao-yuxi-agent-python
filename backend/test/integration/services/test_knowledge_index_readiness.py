"""在已隔离的 PostgreSQL schema 内核对知识索引积压的实际筛选条件。"""

from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text

from yuxi.infrastructure.postgres.manager import pg_manager
from yuxi.modules.system.readiness import _index_backlog

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.self_managed_resources]


async def test_only_outstanding_index_work_contributes(monkeypatch, postgres_sessions):
    """排队的自动索引和运行中的索引计入，手工解析及已完成任务不计入。"""
    async with postgres_sessions() as db:
        await db.execute(text("CREATE TEMP TABLE background_jobs (type text, status text, payload json, created_at timestamptz)"))
        await db.execute(
            text("""
            INSERT INTO background_jobs VALUES
            ('knowledge_index','running','{}',now()-interval '5 minutes'),
            ('knowledge_ingest','pending','{"params":{"auto_index": true}}',now()),
            ('knowledge_ingest','running','{"params":{"auto_index": false}}',now()-interval '1 day'),
            ('knowledge_parse','pending','{}',now()-interval '1 day'),
            ('knowledge_index','failed','{}',now()-interval '1 day')
        """)
        )

        @asynccontextmanager
        async def connection():
            yield db

        monkeypatch.setattr(pg_manager, "get_async_session_context", connection)
        signal = await _index_backlog()
        assert signal["active"] == 2 and 300 <= signal["oldest_seconds"] < 310
        assert signal["status"] == "warning"
        await db.execute(text("DELETE FROM background_jobs WHERE type='knowledge_index' OR status='pending'"))
        signal = await _index_backlog()
        assert signal["active"] == 0 and signal["status"] == "ok"
