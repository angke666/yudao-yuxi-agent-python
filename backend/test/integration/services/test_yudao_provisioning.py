"""芋道托管员工开户在真实 PostgreSQL 上幂等，部门引用随 System 变化同步。"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from test.integration.support.postgres_schema import create_isolated_manager, drop_isolated_schema
from yuxi.migrations.schema import create_business_tables, ensure_business_schema
from yuxi.modules.identity.models import Department, OIDCIdentity, User
from yuxi.modules.identity.services.yudao_execution import managed_uid, provision_managed_employee

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.self_managed_resources]


async def test_provisioning_is_idempotent_and_follows_department_changes():
    schema, admin, engine, manager = await create_isolated_manager("pytest_yudao_provision")
    try:
        await create_business_tables(manager)
        await ensure_business_schema(manager)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def provision(department):
            async with sessions() as db:
                return await provision_managed_employee(db, tenant=21, employee=27, space="studio", department=department)

        # 同一员工并发首次访问只开一个账号。
        users = await asyncio.gather(*(provision(5) for _ in range(4)))
        assert {u.uid for u in users} == {managed_uid("urn:yudao:tenant:21", "27:studio")}

        moved = await provision(9)
        unassigned = await provision(0)
        assert unassigned.uid == moved.uid

        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(User).where(User.uid == moved.uid)) == 1
            assert await db.scalar(select(func.count()).select_from(OIDCIdentity)) == 1
            stored = await db.scalar(select(User).where(User.uid == moved.uid))
            assert stored.role == "user", "持久角色恒为 user，工作台角色只在请求内套用"
            department = await db.scalar(select(Department.name).where(Department.id == stored.department_id))
            assert department == "YD-21-U27", "未分部门的员工落在个人范围"
            names = set((await db.scalars(select(Department.name).where(Department.name.like("YD-21-%")))).all())
            assert names == {"YD-21-D5", "YD-21-D9", "YD-21-U27"}

        async with sessions() as db:
            other_space = await provision_managed_employee(db, tenant=21, employee=27, space="assistant", department=9)
        assert other_space.uid != moved.uid, "不同业务空间拥有独立身份"
    finally:
        await drop_isolated_schema(schema, admin, engine)
