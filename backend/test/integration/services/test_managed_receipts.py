"""芋道托管回执改为显式写入后，Run 终态与模型审计完成必须在同一事务内落回执，且数据库没有触发器。"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from test.integration.services.agent_input_fixtures import start_input_run
from yuxi.migrations.managed_usage import install_managed_usage, upgrade_managed_usage_v2, upgrade_managed_usage_v3
from yuxi.modules.agents.repositories.model_audit import ModelMessageAuditRepository
from yuxi.modules.agents.services.managed_usage import tenant_usage_page
from yuxi.modules.agents.services.run_lifecycle import settle_run
from yuxi.shared.datetime import utc_now

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.self_managed_resources]
pytest_plugins = ["test.integration.services.agent_input_fixtures"]

USAGE = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}


@pytest.fixture
async def managed_schema(sessions):
    """在输入测试库上建立芋道回执表，并把测试用户映射为芋道托管员工。"""
    engine = sessions.kw["bind"]
    async with engine.begin() as conn:
        await install_managed_usage(conn)
        await upgrade_managed_usage_v2(conn)
        await upgrade_managed_usage_v3(conn)
    async with sessions() as db:
        await db.execute(
            text(
                "INSERT INTO oidc_identities (issuer, subject, user_id) "
                "SELECT 'urn:yudao:tenant:901', '41:studio', id FROM users WHERE uid='input-user'"
            )
        )
        await db.commit()
    return sessions


async def _finish_model(db, run_id: str, operation_id: str, usage: dict):
    repo = ModelMessageAuditRepository(db)
    message, _ = await repo.start(
        run_id=run_id,
        thread_id="input-thread",
        worker_id="owner",
        operation_id=operation_id,
        sequence=1,
        started_at=utc_now(),
    )
    await repo.finish(
        run_id=run_id,
        thread_id="input-thread",
        worker_id="owner",
        operation_id=operation_id,
        content="answer",
        finished_at=utc_now(),
        duration_ms=5,
        usage=usage,
    )
    return message


async def test_no_database_triggers_remain(managed_schema):
    async with managed_schema() as db:
        triggers = (
            (await db.execute(text("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'yudao_%' AND NOT tgisinternal"))).scalars().all()
        )
        views = (await db.execute(text("SELECT to_regclass('yudao_model_facts') IS NOT NULL"))).scalar()
    assert triggers == [], "托管回执不再由数据库触发器写入"
    assert views is False


async def test_running_run_has_no_receipt_and_terminal_settlement_writes_it(managed_schema):
    run = await start_input_run(managed_schema)
    async with managed_schema() as db:
        await _finish_model(db, run.id, "model-op-1", USAGE)
        await db.commit()
    async with managed_schema() as db:
        assert (await tenant_usage_page(db, "901"))["data"] == [], "Run 未终态前不生成回执"

    async with managed_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()

    async with managed_schema() as db:
        entries = (await tenant_usage_page(db, "901"))["data"]
    assert len(entries) == 1
    assert entries[0]["employee"] == 41 and entries[0]["space"] == "studio"
    assert entries[0]["operation_id"] == "model-op-1" and entries[0]["usage"] == USAGE

    # 同一 Run 已被确认后再次结算不新增行；重投语义由账本主键兜底。
    async with managed_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()
        entries = (await tenant_usage_page(db, "901"))["data"]
    assert len(entries) == 1


async def test_usage_arriving_after_terminal_updates_receipt_revision(managed_schema):
    run = await start_input_run(managed_schema)
    async with managed_schema() as db:
        # 先以未完成用量写入模型审计，Run 失败终态后回执里 usage 为空。
        await _finish_model(db, run.id, "model-op-2", None)
        await db.commit()
    async with managed_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()
    async with managed_schema() as db:
        first = (await tenant_usage_page(db, "901"))["data"][0]
    assert first["usage"] is None

    # 迟到的用量由模型审计更新带入，显式写回执按修订号递增，且只在原值为空时补充。
    async with managed_schema() as db:
        await db.execute(
            text("UPDATE messages SET usage=CAST(:usage AS jsonb) WHERE run_id=:run_id AND operation_id='model-op-2'"),
            {"usage": '{"input_tokens":3,"output_tokens":2,"total_tokens":5}', "run_id": run.id},
        )
        from yuxi.modules.agents.repositories.managed_receipts import record_managed_receipts

        await record_managed_receipts(db, run.id)
        await db.commit()
    async with managed_schema() as db:
        updated = (await tenant_usage_page(db, "901"))["data"][0]
    assert updated["revision"] == first["revision"] + 1 and updated["usage"] == USAGE


@pytest.fixture
async def app_schema(sessions, monkeypatch):
    """把输入用户改为已绑定 APP 的终端用户，并配置租户带回执的 APP 绑定。"""
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "901")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", "s" * 32)
    monkeypatch.setenv("YUXI_INSTANCE_ID", "plane-a")
    monkeypatch.setenv("YUXI_YUDAO_APP_TENANTS", "app-a=901")
    engine = sessions.kw["bind"]
    async with engine.begin() as conn:
        await install_managed_usage(conn)
        await upgrade_managed_usage_v2(conn)
        await upgrade_managed_usage_v3(conn)
    async with sessions() as db:
        await db.execute(
            text(
                "INSERT INTO users (username,uid,password_hash,role,login_failed_count,is_deleted) "
                "VALUES ('owner','owner-uid','!disabled','user',0,0)"
            )
        )
        await db.execute(
            text(
                "UPDATE users SET user_kind='end_user', owner_user_id=(SELECT id FROM users WHERE uid='owner-uid'), "
                "app_id='app-a', end_user_id='tenant-901-employee-41' WHERE uid='input-user'"
            )
        )
        await db.commit()
    return sessions


async def test_bound_app_end_user_receipt_is_written_and_visible_to_tenant(app_schema):
    run = await start_input_run(app_schema)
    async with app_schema() as db:
        await _finish_model(db, run.id, "model-op-app", USAGE)
        await db.commit()
    async with app_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()
    async with app_schema() as db:
        row = (await db.execute(text("SELECT subject_kind,end_user_id FROM yudao_model_receipts"))).one()
        entries = (await tenant_usage_page(db, "901"))["data"]
    assert row.subject_kind == "app_end_user" and row.end_user_id == "tenant-901-employee-41"
    assert len(entries) == 1
    assert entries[0]["employee"] == 41 and entries[0]["space"] == "app-a"
    assert entries[0]["operation_id"] == "model-op-app" and entries[0]["usage"] == USAGE


async def test_app_receipt_ack_only_clears_own_tenant(app_schema):
    from yuxi.modules.agents.services.managed_usage import acknowledge_usage

    run = await start_input_run(app_schema)
    async with app_schema() as db:
        await _finish_model(db, run.id, "model-op-ack", USAGE)
        await db.commit()
    async with app_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()
    async with app_schema() as db:
        (entry,) = (await tenant_usage_page(db, "901"))["data"]
        await acknowledge_usage(db, "902", [(entry["id"], entry["revision"])])
        assert len((await tenant_usage_page(db, "901"))["data"]) == 1
        await acknowledge_usage(db, "901", [(entry["id"], entry["revision"])])
        assert (await tenant_usage_page(db, "901"))["data"] == []


async def test_unbound_app_end_user_does_not_produce_receipt(app_schema, monkeypatch):
    monkeypatch.setenv("YUXI_YUDAO_APP_TENANTS", "other-app=901")
    run = await start_input_run(app_schema)
    async with app_schema() as db:
        await _finish_model(db, run.id, "model-op-unbound", USAGE)
        await db.commit()
    async with app_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()
    async with app_schema() as db:
        count = await db.scalar(text("SELECT COUNT(*) FROM yudao_model_receipts"))
        entries = (await tenant_usage_page(db, "901"))["data"]
    assert count == 0 and entries == []


async def test_unparseable_end_user_id_is_written_then_marked_invalid(app_schema):
    async with app_schema() as db:
        await db.execute(text("UPDATE users SET end_user_id='__default__' WHERE uid='input-user'"))
        await db.commit()
    run = await start_input_run(app_schema)
    async with app_schema() as db:
        await _finish_model(db, run.id, "model-op-invalid", USAGE)
        await db.commit()
    async with app_schema() as db:
        await settle_run(db=db, run=run, worker_id="owner", status="failed", token_usage={"complete": "true"})
        await db.commit()
    async with app_schema() as db:
        entries = (await tenant_usage_page(db, "901"))["data"]
    assert len(entries) == 1
    assert entries[0]["employee"] is None and entries[0]["space"] is None and entries[0]["invalid"]


class _StubModel:
    metadata = {"yuxi_provider_id": "pytest-provider"}

    async def ainvoke(self, prompt, **kwargs):
        from types import SimpleNamespace

        return SimpleNamespace(usage_metadata={"input_tokens": 4, "output_tokens": 5, "total_tokens": 9})


async def test_auxiliary_model_call_records_bound_app_receipt(app_schema):
    from yuxi.modules.agents.services.managed_usage import auxiliary_model_call

    run = await start_input_run(app_schema)
    await auxiliary_model_call(_StubModel(), "请生成标题", uid="input-user", thread_id="input-thread", purpose="title", run_id=run.id)
    async with app_schema() as db:
        row = (await db.execute(text("SELECT run_id,subject_kind,end_user_id,purpose,usage FROM yudao_model_receipts"))).one()
    assert row.run_id == run.id and row.subject_kind == "app_end_user"
    assert row.end_user_id == "tenant-901-employee-41" and row.purpose == "title"
    assert row.usage == {"input_tokens": 4, "output_tokens": 5, "total_tokens": 9}


async def test_auxiliary_model_call_skips_unbound_app(app_schema, monkeypatch):
    from yuxi.modules.agents.services.managed_usage import auxiliary_model_call

    monkeypatch.setenv("YUXI_YUDAO_APP_TENANTS", "other-app=901")
    run = await start_input_run(app_schema)
    await auxiliary_model_call(_StubModel(), "请生成标题", uid="input-user", thread_id="input-thread", purpose="title", run_id=run.id)
    async with app_schema() as db:
        assert await db.scalar(text("SELECT COUNT(*) FROM yudao_model_receipts")) == 0
