"""芋道委托角色上限在同一会话的任何重新加载中保持一致，且不会写入本地账号。"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from test.integration.support.postgres_schema import create_isolated_manager, drop_isolated_schema
from yuxi.migrations.schema import create_business_tables
from yuxi.modules.identity.models import User
from yuxi.modules.identity.repositories.users import DELEGATED_PRINCIPAL, UserRepository, apply_delegated_role

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.self_managed_resources]


async def test_delegated_role_survives_every_reload_and_is_never_persisted():
    schema, admin, engine, manager = await create_isolated_manager("pytest_delegated_role")
    try:
        await create_business_tables(manager)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users (username,uid,password_hash,role,login_failed_count,is_deleted,user_kind) "
                    "VALUES ('emp','oidc:emp','x','user',0,0,'human')"
                )
            )
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.uid == "oidc:emp"))
            db.info[DELEGATED_PRINCIPAL] = (user.uid, "admin")
            apply_delegated_role(db.sync_session, user)
            assert user.role == "admin"

            # 不同仓储方法与显式刷新都会从数据库重新装载 role，必须仍是委托上限。
            assert (await UserRepository(db).get_by_uid_with_db(db, "oidc:emp")).role == "admin"
            assert (await UserRepository(db).lock_active_human("oidc:emp")).role == "admin"
            await db.refresh(user)
            assert user.role == "admin"
            db.expire_all()
            assert (await db.scalar(select(User).where(User.uid == "oidc:emp"))).role == "admin"

            user.username = "renamed"
            await db.commit()

        async with engine.connect() as conn:
            stored = (await conn.execute(text("SELECT role, username FROM users WHERE uid='oidc:emp'"))).one()
        assert stored.role == "user", "委托上限不得写入本地账号"
        assert stored.username == "renamed", "同一会话的其他修改照常提交"

        async with sessions() as other:
            assert (await other.scalar(select(User).where(User.uid == "oidc:emp"))).role == "user", "其他会话不受影响"
    finally:
        await drop_isolated_schema(schema, admin, engine)
